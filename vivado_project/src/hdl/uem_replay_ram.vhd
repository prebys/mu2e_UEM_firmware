-- One 512 x 64 simple dual-port RAM. The bus owns writes only while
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
    ready_slots : out std_logic_vector(3 downto 0);

    gate_reset, gate_accept, sample_valid : in std_logic;
    mode : in std_logic_vector(2 downto 0);
    adc_in : in std_logic_vector(63 downto 0);
    samples : out std_logic_vector(63 downto 0)
  );
end entity;

architecture rtl of uem_replay_ram is
  signal ram : replay_memory_t := presets;
  attribute ram_style : string;
  attribute ram_style of ram : signal is "block";

  signal held, loading, error, store_word : std_logic := '0';
  signal published : std_logic_vector(3 downto 0) := "1111";
  signal slot : unsigned(1 downto 0) := "00";
  signal halves : unsigned(8 downto 0) := (others => '0');
  signal bus_addr : unsigned(8 downto 0);
  signal bus_word : std_logic_vector(63 downto 0);
  signal crc : std_logic_vector(31 downto 0) := (others => '1');
  signal shift_data : std_logic_vector(31 downto 0);
  signal remaining : natural range 0 to 32 := 0;
  signal crc_busy : std_logic;

  signal read_addr : unsigned(8 downto 0) := (others => '0');
  signal ram_q, word_q : std_logic_vector(63 downto 0);
  signal playing, prime, advance, fetch, shift_word, final_fetch, last, done : std_logic := '0';
begin
  -- Register the write inputs before the RAM. There is at least one
  -- full CRC interval between the last write and publication.
  process (bus_clk)
  begin
    if rising_edge(bus_clk) then
      if store_word = '1' then
        ram(to_integer(bus_addr)) <= bus_word;
      end if;
    end if;
  end process;

  crc_busy <= '1' when remaining /= 0 else '0';
  checksum <= not crc;
  ready_slots <= published when loading = '0' else "0000";
  status <= x"52" & "000" & std_logic_vector(halves) & published &
            std_logic_vector(slot) & "00" & locked & error & crc_busy & loading;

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
        elsif addr = x"00C4" and unsigned(data) <= 3 then
          -- BEGIN invalidates the destination even if the host disappears.
          slot <= unsigned(data(1 downto 0));
          published(to_integer(unsigned(data(1 downto 0)))) <= '0';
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
      if fetch = '1' then
        ram_q <= ram(to_integer(read_addr));
      end if;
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
      if gate_reset = '1' or mode(2) = '0' then
        playing <= '0';
        advance <= '0';
        done <= '0';
      elsif gate_accept = '1' then
        playing <= '1';
        read_addr <= unsigned(mode(1 downto 0)) & "0000000";
        prime <= '1';
        advance <= '0';
        final_fetch <= '0';
        last <= '0';
        done <= '0';
      else
        if fetch = '1' then
          if read_addr(6 downto 0) = 127 then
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
