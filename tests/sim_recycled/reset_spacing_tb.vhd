-- Check the synthesized path's source architecture directly, with no
-- simulation reset extension. One tick here is a 4 ns ADC clock period.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity reset_spacing_tb is end entity;

architecture test of reset_spacing_tb is
  signal clk, clear, gate : std_logic := '0';
  signal rst, height_valid, area_valid : std_logic;
  signal height : std_logic_vector(63 downto 0);
  signal area : std_logic_vector(191 downto 0);
  signal samples : std_logic_vector(63 downto 0) := (others => '0');
begin
  clk <= not clk after 2 ns;
  dut : entity work.recycled_peak(pipeline)
    port map (clk, '0', clear, gate, samples(63 downto 48), samples(47 downto 32),
              samples(31 downto 16), samples(15 downto 0), x"ff9c",
              rst, height_valid, area_valid, height, area);

  process
    procedure tick(expected : std_logic) is
    begin
      wait until falling_edge(clk);
      assert rst = expected report "FIFO reset width or spacing changed" severity failure;
    end procedure;
    procedure exercise(clear_ticks, gap : positive) is
      variable delay : natural := 0;
    begin
      clear <= '1';
      for i in 1 to clear_ticks loop tick('1'); end loop;
      clear <= '0';
      for i in clear_ticks+1 to 6 loop tick('1'); end loop;
      for i in 1 to gap loop tick('0'); end loop;
      if gap < 12 then delay := 12 - gap; end if;

      -- Replay early-49 from the overlap benchmark. The FIFO pulse can
      -- move, but detector output times and sample tags must stay fixed.
      for i in 0 to 31 loop
        if i < 15 then gate <= '1'; else gate <= '0'; end if;
        case i is
          when 12 => samples <= x"0000f800fd00fd00";
          when 13 => samples <= x"fd00fd00fd00fd00";
          when 14 => samples <= x"fd00000000000000";
          when others => samples <= (others => '0');
        end case;
        if i >= delay and i < delay+6 then tick('1'); else tick('0'); end if;
        if i = 22 then
          assert height_valid = '1' and height = x"5000000e0000f800"
            report "early height or timestamp changed" severity failure;
        else
          assert height_valid = '0' severity failure;
        end if;
        if i = 28 then
          assert area_valid = '1' and area = x"1111f800ffffe300fffff8000000000e0000000c00000011"
            report "clipped area or timestamp changed" severity failure;
        else
          assert area_valid = '0' severity failure;
        end if;
      end loop;
    end procedure;
  begin
    tick('0');
    for gap in 1 to 13 loop
      exercise(1, gap);
      exercise(4, gap);  -- zero-length gate
      exercise(32, gap); -- held software clear
    end loop;
    report "PASS 39 reset spacing and boundary peak cases";
    std.env.finish;
  end process;
end architecture;
