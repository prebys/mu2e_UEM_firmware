library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity uem_raw_readout is
  generic (use_adc_settings : boolean := false);
  port (
    bus_clk, adc_clk, readout_clk : in std_logic;
    config_write : in std_logic;
    -- Enable, channel, first tick, group count, height quota, area quota.
    config_in : in std_logic_vector(46 downto 0);
    config_status : out std_logic_vector(3 downto 0);
    adc_reset, gate_accept, sample_valid : in std_logic;
    channel0, channel1, channel2, channel3 : in std_logic_vector(63 downto 0);
    readout_reset, request, ready : in std_logic;
    enabled : out std_logic;
    height_quota, area_quota : out std_logic_vector(8 downto 0);
    valid, done : out std_logic;
    data : out std_logic_vector(31 downto 0)
  );
end entity;

architecture rtl of uem_raw_readout is
  signal config_bus, config_meta, config_sync, config_adc : std_logic_vector(46 downto 0) := (others => '0');
  signal config_tag, config_ack : std_logic := '0';
  signal config_tag_sync : std_logic_vector(2 downto 0) := (others => '0');
  signal config_ack_sync : std_logic_vector(1 downto 0) := (others => '0');

  signal current_config : std_logic_vector(46 downto 0);
  signal gate_config : std_logic_vector(46 downto 0) := (others => '0');
  signal skip_ticks : unsigned(15 downto 0) := (others => '0');
  signal remaining, captured : unsigned(9 downto 0) := (others => '0');
  -- Enable, channel, first tick, captured group count, height quota, area quota.
  signal gate_metadata, metadata_meta, metadata_sync : std_logic_vector(46 downto 0) := (others => '0');

  type raw_ram_t is array (0 to 511) of std_logic_vector(63 downto 0);
  signal ram : raw_ram_t;
  attribute ram_style : string;
  attribute ram_style of ram : signal is "block";
  signal write_data, read_data : std_logic_vector(63 downto 0);
  signal write_pending : std_logic := '0';
  signal write_index, read_index : unsigned(8 downto 0) := (others => '0');
  type state_t is (Idle, Marker, Descriptor, FirstTick, Fetch, LowWord, HighWord, Trailer, Finished, WaitRelease);
  signal state : state_t := Idle;

  attribute ASYNC_REG : string;
  attribute ASYNC_REG of config_meta, config_sync, config_tag_sync, config_ack_sync : signal is "TRUE";
  attribute ASYNC_REG of metadata_meta, metadata_sync : signal is "TRUE";
begin
  -- The integrated design supplies an already-acknowledged ADC-domain
  -- settings bank. Standalone users retain the original bus handshake.
  current_config <= config_in when use_adc_settings else config_adc;
  config_status <= (config_tag xor config_ack_sync(1)) & config_bus(45 downto 44) & config_bus(46);

  process (bus_clk)
  begin
    if rising_edge(bus_clk) then
      config_ack_sync <= config_ack_sync(0) & config_ack;
      if config_write = '1' and config_ack_sync(1) = config_tag then
        config_bus <= config_in;
        config_tag <= not config_tag;
      end if;
    end if;
  end process;

  process (adc_clk)
  begin
    if rising_edge(adc_clk) then
      config_meta <= config_bus;
      config_sync <= config_meta;
      config_tag_sync <= config_tag_sync(1 downto 0) & config_tag;
      if config_tag_sync(2) /= config_ack then
        config_adc <= config_sync;
        config_ack <= config_tag_sync(2);
      end if;

      case gate_config(45 downto 44) is
        when "00" => write_data <= channel0;
        when "01" => write_data <= channel1;
        when "10" => write_data <= channel2;
        when others => write_data <= channel3;
      end case;
      write_pending <= '0';
      if adc_reset = '1' then
        gate_config <= (others => '0');
        captured <= (others => '0');
        remaining <= (others => '0');
      elsif gate_accept = '1' then
        gate_config <= current_config;
        skip_ticks <= unsigned(current_config(43 downto 28));
        captured <= (others => '0');
        remaining <= unsigned(current_config(27 downto 18));
      elsif gate_config(46) = '1' and sample_valid = '1' then
        if skip_ticks /= 0 then
          skip_ticks <= skip_ticks - 1;
        elsif remaining /= 0 then
          write_pending <= '1';
          write_index <= captured(8 downto 0);
          captured <= captured + 1;
          remaining <= remaining - 1;
        end if;
      end if;
    end if;
  end process;

  process (adc_clk)
  begin
    if rising_edge(adc_clk) then
      if write_pending = '1' then
        ram(to_integer(write_index)) <= write_data;
      end if;
    end if;
  end process;

  process (readout_clk)
  begin
    if rising_edge(readout_clk) then
      if state = Fetch then
        read_data <= ram(to_integer(read_index));
      end if;
    end if;
  end process;

  -- Gate acknowledgment holds the bank and metadata until final event completion.
  -- Readout consumes the count only after the common packet header is written.
  gate_metadata <= gate_config(46 downto 28) & std_logic_vector(captured) & gate_config(17 downto 0);
  process (readout_clk)
  begin
    if rising_edge(readout_clk) then
      metadata_meta <= gate_metadata;
      metadata_sync <= metadata_meta;
      if readout_reset = '1' then
        state <= Idle;
      else
        case state is
          when Idle =>
            if request = '1' then
              read_index <= (others => '0');
              state <= Marker;
            end if;
          when Marker =>
            if ready = '1' then state <= Descriptor; end if;
          when Descriptor =>
            if ready = '1' then state <= FirstTick; end if;
          when FirstTick =>
            if ready = '1' then
              if unsigned(metadata_sync(27 downto 18)) = 0 then
                state <= Trailer;
              else
                state <= Fetch;
              end if;
            end if;
          when Fetch =>
            state <= LowWord;
          when LowWord =>
            if ready = '1' then state <= HighWord; end if;
          when HighWord =>
            if ready = '1' then
              if resize(read_index, 10) + 1 = unsigned(metadata_sync(27 downto 18)) then
                state <= Trailer;
              else
                read_index <= read_index + 1;
                state <= Fetch;
              end if;
            end if;
          when Trailer =>
            if ready = '1' then state <= Finished; end if;
          when Finished =>
            state <= WaitRelease;
          when WaitRelease =>
            if request = '0' then state <= Idle; end if;
        end case;
      end if;
    end if;
  end process;

  enabled <= metadata_sync(46);
  height_quota <= metadata_sync(17 downto 9);
  area_quota <= metadata_sync(8 downto 0);
  valid <= '1' when state = Marker or state = Descriptor or state = FirstTick or
                    state = LowWord or state = HighWord or state = Trailer else '0';
  done <= '1' when state = Finished else '0';

  with state select data <=
    x"52415731" when Marker,
    "000000" & metadata_sync(27 downto 18) & "00000000000000" & metadata_sync(45 downto 44) when Descriptor,
    x"0000" & metadata_sync(43 downto 28) when FirstTick,
    read_data(31 downto 0) when LowWord,
    read_data(63 downto 32) when HighWord,
    x"fefefefe" when Trailer,
    (others => '0') when others;
end architecture;
