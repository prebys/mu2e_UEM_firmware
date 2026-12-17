library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

package uem_profile is
  subtype word_t is std_logic_vector(31 downto 0);
  subtype reg_t is std_logic_vector(15 downto 0);
  type settings_t is record
    adc0_threshold, adc1_threshold, buffer_csr : word_t;
    trigger_mask : std_logic_vector(7 downto 0);
    prescale : std_logic_vector(15 downto 0);
    gate_ticks, groups, submax, threshold, height_limit, area_limit : word_t;
    card : std_logic;
    -- Bit 4 selects RAW4. Bit 3 is reserved for pending on bus readback.
    raw_mode : std_logic_vector(4 downto 0);
    replay : std_logic_vector(6 downto 0); -- enable, first slot
    first_tick : std_logic_vector(15 downto 0);
  end record;

  -- The smallest complete quota is one two-word height and one six-word area.
  constant initial_settings : settings_t := (
    buffer_csr => x"00000001", trigger_mask => x"00", prescale => x"0000",
    groups => x"00000001", height_limit => x"00000001", area_limit => x"00000005",
    card => '0', replay => (others => '0'), raw_mode => "00000", first_tick => x"0000", others => x"00000000"
  );
  function is_setting(address : reg_t) return boolean;
  function changed(old : settings_t; address : reg_t; data : word_t) return settings_t;
  function valid(old : settings_t; address : reg_t; data : word_t) return boolean;
end package;

package body uem_profile is
  function is_setting(address : reg_t) return boolean is
  begin
    case address is
      when x"0030" | x"0034" | x"0038" | x"003c" | x"0040" | x"0044" | x"0048" |
           x"004c" | x"0050" | x"0054" | x"0058" | x"0078" | x"009c" | x"00a0" | x"00c0" => return true;
      when others => return false;
    end case;
  end;

  function changed(old : settings_t; address : reg_t; data : word_t) return settings_t is
    variable p : settings_t := old;
  begin
    case address is
      when x"0030" => p.adc0_threshold := data;
      when x"0034" => p.adc1_threshold := data;
      when x"0038" => p.buffer_csr := data;
      when x"003c" => p.trigger_mask := data(7 downto 0);
      when x"0040" => p.prescale := data(15 downto 0);
      when x"0044" => p.gate_ticks := data;
      when x"0048" => p.groups := data;
      when x"004c" => p.submax := data;
      when x"0050" => p.threshold := data;
      when x"0054" => p.height_limit := data;
      when x"0058" => p.area_limit := data;
      when x"0078" => p.card := data(0);
      when x"009c" => p.raw_mode := data(4 downto 0);
      when x"00a0" => p.first_tick := data(15 downto 0);
      when x"00c0" => p.replay := data(6 downto 0);
      when others => null;
    end case;
    return p;
  end;

  -- Four peak channels share the descriptor. Peak limits are words minus
  -- one. In subevent zero each raw group adds one word pair per enabled ADC.
  function fits(p : settings_t) return boolean is
    variable pairs, raw_pairs : unsigned(11 downto 0);
  begin
    pairs := shift_left(resize(unsigned(p.height_limit(8 downto 0)), 12) +
                        unsigned(p.area_limit(8 downto 0)), 1);
    if p.raw_mode(0) = '1' then
      raw_pairs := resize(unsigned(p.groups(9 downto 0)), raw_pairs'length);
      if p.raw_mode(4) = '1' then
        raw_pairs := shift_left(raw_pairs, 2);
      end if;
      pairs := pairs + raw_pairs;
    end if;
    return pairs <= 988; -- 1976 words
  end;

  -- Compile the set of legal six-word boundaries into a small lookup table.
  function area_endings return std_logic_vector is
    variable allowed : std_logic_vector(511 downto 0) := (others => '0');
  begin
    for i in 1 to 85 loop allowed(6*i-1) := '1'; end loop;
    return allowed;
  end;
  constant area_ok : std_logic_vector(511 downto 0) := area_endings;

  function valid(old : settings_t; address : reg_t; data : word_t) return boolean is
    variable v : unsigned(31 downto 0) := unsigned(data);
  begin
    case address is
      when x"0038" => return (data and x"70fffffe") = x"00000000";
      when x"003c" => return v <= 255;
      when x"0040" | x"0050" => return v <= 65535;
      when x"0044" => return v <= 300000000 and old.replay(6) = '0';
      -- For nonzero gates adc_trigger presents delay+2 quartets.
      when x"00c0" => return v = 0 or
          (v >= 64 and v <= 127 and unsigned(old.gate_ticks) >= 1 and unsigned(old.gate_ticks) <= 8190);
      when x"0048" => return old.raw_mode(0) = '0' and v >= 1 and v <= 512;
      when x"004c" => return v <= 99;
      when x"0054" => return old.raw_mode(0) = '0' and v <= 511 and data(0) = '1'
                            and fits(changed(old, address, data));
      when x"0058" => return old.raw_mode(0) = '0' and v <= 511 and
                            area_ok(to_integer(v(8 downto 0))) = '1' and fits(changed(old, address, data));
      when x"0078" => return v <= 1;
      when x"009c" =>
        -- Groups are programmed while disarmed. Only the exact RAW4
        -- command may set bit 4, with 1..128 groups per channel.
        return (v <= 7 or (data = x"00000011" and unsigned(old.groups) >= 1
                           and unsigned(old.groups) <= 128))
               and fits(changed(old, address, data));
      when x"00a0" => return old.raw_mode(0) = '0' and v <= 65535;
      when others => return true;
    end case;
  end;
end package body;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.uem_profile.all;

entity uem_acquisition_settings is
  generic (experimental_gate_ack : boolean := false;
           use_sample_replay : boolean := false);
  port (
    bus_clk, adc_clk, readout_clk : in std_logic;
    write_enable : in std_logic;
    address : in reg_t;
    data : in word_t;
    gate_reset, gate_accept, gate_busy : in std_logic;
    bus_settings, adc_settings : out settings_t;
    readout_height, readout_area, readout_submax : out word_t;
    config_status : out word_t;
    trigger_inhibit : out std_logic;
    replay_ready : in std_logic_vector(63 downto 0) := (others => '0'); -- bus domain
    stream_on : in std_logic := '0' -- ADC domain
  );
end entity;

architecture rtl of uem_acquisition_settings is
  type transfer_t is (Idle, ValidateWrite, CheckSlot, WaitAck);
  signal slot_index, slots_left : unsigned(5 downto 0) := (others => '0');
  signal state : transfer_t := Idle;
  signal recovery, superseded : std_logic := '0';
  signal committed, applied : settings_t := initial_settings;
  signal held, pending, gate_error, invalid_error, busy_error, rejected : std_logic := '0';
  signal counting, busy_adc, reject_adc, tag, ack : std_logic := '0';
  signal request_bus, request_meta, request_sync : std_logic_vector(47 downto 0) := (others => '0');
  signal tag_sync, ack_sync : std_logic_vector(2 downto 0) := (others => '0');
  signal busy_sync, reject_sync : std_logic_vector(1 downto 0) := "00";
  signal source_change : std_logic_vector(2 downto 0) := "000";
  signal gate_readout, readout_meta, readout_sync : std_logic_vector(24 downto 0) := (others => '0');
  attribute ASYNC_REG : string;
  attribute ASYNC_REG of request_meta, request_sync, tag_sync, ack_sync : signal is "TRUE";
  attribute ASYNC_REG of busy_sync, reject_sync, readout_meta, readout_sync : signal is "TRUE";
begin
  process (committed, recovery)
    variable view_bus : settings_t;
  begin
    view_bus := committed;
    if experimental_gate_ack then view_bus.buffer_csr(31) := recovery; end if;
    bus_settings <= view_bus;
  end process;
  pending <= '0' when state = Idle else '1';
  config_status <= (0 => gate_error, 1 => busy_error, 2 => invalid_error,
                    3 => pending, 4 => busy_sync(1), 5 => rejected, others => '0');

  -- The bus never waits indefinitely for a missing ADC clock. Read pending,
  -- then inspect the result and read back the committed register. There is
  -- one outstanding transaction and no queue of writes to apply after idle.
  process (bus_clk)
    variable reg : reg_t;
    variable value : word_t;
    variable final_offset : unsigned(12 downto 0);
  begin
    if rising_edge(bus_clk) then
      busy_sync <= busy_sync(0) & busy_adc;
      ack_sync <= ack_sync(1 downto 0) & ack;
      reject_sync <= reject_sync(0) & reject_adc;
      held <= write_enable;
      reg := request_bus(47 downto 32);
      value := request_bus(31 downto 0);
      -- Clear earlier errors before evaluating this edge. A simultaneous
      -- new rejection is visible even if its sticky bit is being cleared.
      if write_enable = '1' and held = '0' and address = x"00bc" then
        if data(0) = '1' then gate_error <= '0'; end if;
        if data(1) = '1' then busy_error <= '0'; end if;
        if data(2) = '1' then invalid_error <= '0'; end if;
      end if;
      case state is
        when Idle => null;
        when ValidateWrite =>
          if not valid(committed, reg, value) then
            invalid_error <= '1';
            rejected <= '1';
            state <= Idle;
          elsif use_sample_replay and reg = x"00c0" and value(6) = '1' then
            -- The last of gate_ticks+2 valid quartets has offset gate_ticks+1.
            final_offset := unsigned(committed.gate_ticks(12 downto 0)) + 1;
            slot_index <= unsigned(value(5 downto 0));
            slots_left <= final_offset(12 downto 7);
            state <= CheckSlot;
          else
            tag <= not tag;
            state <= WaitAck;
          end if;
        when CheckSlot =>
          -- Validate one 128-quartet slot per bus clock. Pending locks
          -- uploads through the ADC acknowledgement. Reject holes and wrap.
          if replay_ready(to_integer(slot_index)) = '0' or
             (slot_index = 63 and slots_left /= 0) then
            invalid_error <= '1';
            rejected <= '1';
            state <= Idle;
          elsif slots_left = 0 then
            tag <= not tag;
            state <= WaitAck;
          else
            slot_index <= slot_index + 1;
            slots_left <= slots_left - 1;
          end if;
        when WaitAck =>
          if ack_sync(2) = tag then
            if reject_sync(1) = '1' then
              busy_error <= '1';
              -- Preserve bit 5 for a newer recovery command. The sticky
              -- error still reports the outstanding command's rejection.
              if superseded = '0' then rejected <= '1'; end if;
            else
              committed <= changed(committed, reg, value);
            end if;
            state <= Idle;
          end if;
      end case;

      if write_enable = '1' and held = '0' and is_setting(address) and
         (address /= x"00c0" or use_sample_replay) then
        rejected <= '0';
        if address = x"0044" and unsigned(data) > 300000000 then
          gate_error <= '1';
          rejected <= '1';
        elsif not experimental_gate_ack then
          committed <= changed(committed, address, data);
        elsif address = x"0038" and (data(31) = '1' or recovery = '1') then
          -- Explicit recovery can abort an in-flight event. A reset edge
          -- does not grant permission to change any other field.
          recovery <= data(31);
          superseded <= '1';
        elsif state /= Idle or busy_sync(1) = '1' or recovery = '1' then
          busy_error <= '1';
          rejected <= '1';
        else
          superseded <= '0';
          request_bus <= address & data;
          state <= ValidateWrite;
        end if;
      end if;
    end if;
  end process;

  acknowledged : if experimental_gate_ack generate
    adc_settings <= applied;
    trigger_inhibit <= source_change(2);
    -- A gate stays busy from its accepted edge until the *formatter* returns
    -- the token, including the interval before the handoff first asserts busy.
    process (adc_clk)
      variable reg : reg_t;
    begin
      if rising_edge(adc_clk) then
        request_meta <= request_bus;
        request_sync <= request_meta;
        tag_sync <= tag_sync(1 downto 0) & tag;
        source_change <= source_change(1 downto 0) & '0';
        if gate_reset = '1' or gate_busy = '1' then
          counting <= '0';
        elsif gate_accept = '1' then
          counting <= '1';
        end if;
        busy_adc <= gate_reset or gate_accept or counting or gate_busy;

        if tag_sync(2) /= ack then
          -- Resolve a race against the actual ADC decision, regardless of
          -- the bus's synchronized view. Never wait for a busy gate to end.
          ack <= tag_sync(2);
          reg := request_sync(47 downto 32);
          reject_adc <= '1';
          if (gate_reset or gate_accept or counting or gate_busy) = '0' and
             not (use_sample_replay and reg = x"00c0" and stream_on = '1') then
            reject_adc <= '0';
            applied <= changed(applied, reg, request_sync(31 downto 0));
            -- Let both input-selection synchronizers settle. Any previous
            -- qualified decision in this interval is counted as rejected.
            if reg = x"003c" or reg = x"0078" then source_change <= "111"; end if;
          end if;
        end if;
        if gate_accept = '1' then
          gate_readout <= applied.submax(6 downto 0) &
                          applied.height_limit(8 downto 0) & applied.area_limit(8 downto 0);
        end if;
      end if;
    end process;

    -- The gate snapshot is held until the handoff acknowledgement. Even a
    -- zero gate takes another ADC edge to issue the token and two GMII edges
    -- to synchronize it. No consumer can read quotas before the request.
    process (readout_clk)
    begin
      if rising_edge(readout_clk) then
        readout_meta <= gate_readout;
        readout_sync <= readout_meta;
      end if;
    end process;
    readout_height <= (31 downto 9 => '0') & readout_sync(17 downto 9);
    readout_area <= (31 downto 9 => '0') & readout_sync(8 downto 0);
    readout_submax <= (31 downto 7 => '0') & readout_sync(24 downto 18);
  end generate;

  legacy : if not experimental_gate_ack generate
    adc_settings <= committed;
    trigger_inhibit <= '0';
    readout_height <= committed.height_limit;
    readout_area <= committed.area_limit;
    readout_submax <= committed.submax;
  end generate;
end architecture;
