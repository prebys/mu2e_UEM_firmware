-- Calibrate the pin observer independently of the detector and its history.
library ieee;
use ieee.std_logic_1164.all;

entity fifo_controls_tb is end;
architecture test of fifo_controls_tb is
  signal rst, wr, rd, we, re : std_logic := '0';
begin
  wr <= not wr after 2 ns;
  rd <= not rd after 4 ns;
  control : entity work.peakhigh_fifo(observed)
    port map (rst, wr, open, x"123456789abcdef0", we, rd, open, open, open, re);

  process
    procedure pulse(width, delay : time) is
    begin
      rst <= '1';
      wait for width;
      rst <= '0';
      wait for delay;
      we <= '1';
      wait for 4 ns;
      we <= '0';
      re <= '1';
      wait for 8 ns;
      re <= '0';
      wait for 80 ns;
    end procedure;
  begin
    wait for 17 ns;
    pulse(4 ns, 240 ns);  -- overlaps a read edge, still too short
    pulse(8 ns, 240 ns);  -- absolute minimum
    pulse(24 ns, 240 ns); -- recommended width
    pulse(256 ns, 240 ns);
    pulse(24 ns, 16 ns);  -- both enables too early
    std.env.finish;
  end process;
end architecture;
