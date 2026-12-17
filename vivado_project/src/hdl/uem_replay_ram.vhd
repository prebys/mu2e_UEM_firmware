-- 8192 x 64 simple dual-port RAM. The bus owns writes only while
-- disarmed. The ADC owns reads only after an acknowledged arm request.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.replay_presets.all;

entity uem_replay_ram is
  port (
    bus_clk, adc_clk : in std_logic;
    wr, locked : in std_logic;
    addr : in std_logic_vector(15 downto 0);
    data : in std_logic_vector(31 downto 0);
    status, checksum : out std_logic_vector(31 downto 0);
    ready_slots : out std_logic_vector(63 downto 0);

    gate_reset, gate_accept, sample_valid : in std_logic;
    mode : in std_logic_vector(6 downto 0);
    adc_in : in std_logic_vector(63 downto 0);
    samples : out std_logic_vector(63 downto 0)
  );
end entity;

architecture rtl of uem_replay_ram is
  -- Each 8192 x 4 slice fits one RAMB36. All sixteen read in parallel,
  -- so the 250 MHz path does not need a 16-to-1 output multiplexor.
  type slice_t is array(0 to 8191) of std_logic_vector(3 downto 0);
  function initial_slice(index : natural) return slice_t is
    variable contents : slice_t := (others => (others => '0'));
  begin
    for i in presets'range loop
      contents(i) := presets(i)(4*index+3 downto 4*index);
    end loop;
    return contents;
  end function;

  signal held, loading, error, store_word : std_logic := '0';
  signal published : std_logic_vector(63 downto 0) := x"000000000000000F";
  signal slot : unsigned(5 downto 0) := (others => '0');
  signal halves : unsigned(8 downto 0) := (others => '0');
  signal bus_addr : unsigned(12 downto 0);
  signal bus_word : std_logic_vector(63 downto 0);
  signal crc : std_logic_vector(31 downto 0) := (others => '1');
  signal shift_data : std_logic_vector(31 downto 0);
  signal remaining : natural range 0 to 32 := 0;
  signal crc_busy : std_logic;

  signal read_addr : unsigned(12 downto 0) := (others => '0');
  signal ram_q, word_q : std_logic_vector(63 downto 0);
  signal playing, prime, advance, fetch, shift_word, final_fetch, last, done : std_logic := '0';
begin
  -- Register the write inputs before the RAM. There is at least one
  -- full CRC interval between the last write and publication.
  slices : for i in 0 to 15 generate
    constant lo : natural := 4*i;
    signal ram : slice_t := initial_slice(i);
    attribute ram_style : string;
    attribute ram_style of ram : signal is "block";
  begin
    process (bus_clk)
    begin
      if rising_edge(bus_clk) then
        if store_word = '1' then
          ram(to_integer(bus_addr)) <= bus_word(lo+3 downto lo);
        end if;
      end if;
    end process;

    process (adc_clk)
    begin
      if rising_edge(adc_clk) then
        if fetch = '1' then
          ram_q(lo+3 downto lo) <= ram(to_integer(read_addr));
        end if;
      end if;
    end process;
  end generate;

  crc_busy <= '1' when remaining /= 0 else '0';
  checksum <= not crc;
  ready_slots <= published when loading = '0' else (others => '0');
  status <= x"52" & "000" & std_logic_vector(halves) & "00" &
            std_logic_vector(slot) & locked & error & crc_busy & loading;

  process (bus_clk)
  begin
    if rising_edge(bus_clk) then
      held <= wr;
      store_word <= '0';
      -- Reflected IEEE CRC-32 on little-endian signed sample bytes.
      if remaining /= 0 then
        remaining <= remaining - 1;
        shift_data <= '0' & shift_data(31 downto 1);
        if (crc(0) xor shift_data(0)) = '1' then
          crc <= ('0' & crc(31 downto 1)) xor x"EDB88320";
        else
          crc <= '0' & crc(31 downto 1);
        end if;
      end if;

      if wr = '1' and held = '0' and
         (addr = x"00C4" or addr = x"00C8" or addr = x"00CC" or addr = x"00D0") then
        if locked = '1' or crc_busy = '1' then
          error <= '1';
        elsif addr = x"00C4" and unsigned(data) <= 63 then
          -- BEGIN invalidates the destination even if the host disappears.
          slot <= unsigned(data(5 downto 0));
          published(to_integer(unsigned(data(5 downto 0)))) <= '0';
          halves <= (others => '0');
          loading <= '1';
          error <= '0';
          crc <= (others => '1');
        elsif addr = x"00C4" and data = x"FFFFFFFF" then
          loading <= '0'; -- abort, never revalidate a partial image
          error <= '0';
        elsif loading = '0' or error = '1' then
          error <= '1';
        elsif addr = x"00D0" then
          if halves = 256 and data = not crc then
            published(to_integer(slot)) <= '1';
            loading <= '0';
          else
            error <= '1';
          end if;
        elsif halves < 256 and ((addr = x"00C8" and halves(0) = '0') or
                                (addr = x"00CC" and halves(0) = '1')) then
          halves <= halves + 1;
          shift_data <= data;
          remaining <= 32;
          if halves(0) = '0' then
            bus_word(31 downto 0) <= data;
          else
            bus_word(63 downto 32) <= data;
            bus_addr <= slot & halves(7 downto 1);
            store_word <= '1';
          end if;
        else
          error <= '1';
        end if;
      end if;
    end if;
  end process;

  -- Use both reset clocks before the first valid quartet to fill the RAM
  -- output and a local register. Advance only as each quartet is consumed.
  shift_word <= advance or (playing and sample_valid and not last and not done);
  fetch <= prime or (shift_word and not final_fetch);
  process (adc_clk)
  begin
    if rising_edge(adc_clk) then
      if shift_word = '1' then
        word_q <= ram_q;
      end if;
    end if;
  end process;

  process (adc_clk)
  begin
    if rising_edge(adc_clk) then
      prime <= '0';
      advance <= prime;
      if gate_reset = '1' or mode(6) = '0' then
        playing <= '0';
        advance <= '0';
        done <= '0';
      elsif gate_accept = '1' then
        playing <= '1';
        read_addr <= unsigned(mode(5 downto 0)) & "0000000";
        prime <= '1';
        advance <= '0';
        final_fetch <= '0';
        last <= '0';
        done <= '0';
      else
        if fetch = '1' then
          -- A gate can cross any number of slot boundaries. Never wrap.
          if read_addr = 8191 then
            final_fetch <= '1';
          else
            read_addr <= read_addr + 1;
          end if;
        end if;
        if shift_word = '1' then
          last <= final_fetch;
        end if;
        if sample_valid = '1' and last = '1' then
          done <= '1';
        end if;
      end if;
    end if;
  end process;

  -- No extra clock in bypass. Overrun never splices in live data or wraps.
  samples <= adc_in when playing = '0' else
             word_q when done = '0' else (others => '0');
end architecture;
