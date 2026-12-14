-- The ADC register must be the only driver of both FIFO reset inputs.
-- Test the ordinary first write, a zero gate and recovery during a write.
library ieee;
use ieee.std_logic_1164.all;

entity fifo_clear_tb is end;
architecture sim of fifo_clear_tb is
  signal clk, clear, write_sample : std_logic := '0';
  signal reset : std_logic := '1';
  signal fifo_reset, height_we, area_we : std_logic;
begin
  clk <= not clk after 2 ns;
  dut : entity work.sumarea_module port map (
    clk_a => clk, clk_b => clk, rst => reset, clear_fifo => clear,
    inwr => write_sample, startplus => '0', inbusy => '0',
    datain_org0 => x"0000", datain_org1 => x"0000",
    datain_org2 => x"0000", datain_org3 => x"0000", ithr => x"0000ff00",
    wrdata => open, outevent_number => open, sumpeak_out => open, orst => fifo_reset,
    owr_peak_height => height_we, owr_peak_sum => area_we, dout_sum => open, dout_height => open);

  process
    variable previous : std_logic := '0';
    procedure step(r, c, w, expected : std_logic) is
    begin
      wait until falling_edge(clk);
      reset <= r;
      clear <= c;
      write_sample <= w;
      wait for 1 ns;
      assert fifo_reset = previous report "combinational reset edge" severity failure;
      wait until rising_edge(clk);
      wait for 1 ns;
      assert fifo_reset = expected report "wrong FIFO reset width or latency" severity failure;
      assert height_we = '0' and area_we = '0' report "unexpected peak" severity failure;
      previous := expected;
    end procedure;
  begin
    for i in 1 to 5 loop step('1', '0', '0', '0'); end loop;
    for i in 1 to 4 loop
      step('0', '0', '0', '0');
      step('0', '0', '1', '1');
      for k in 1 to 10 loop step('0', '0', '1', '0'); end loop;
      step('1', '1', '1', '1');
      for k in 1 to i loop step('1', '1', '0', '1'); end loop;
      step('0', '0', '0', '0');
      for k in 1 to 4 loop step('1', '1', '0', '1'); end loop;
      step('0', '0', '0', '0');
    end loop;
    report "PASS registered peak FIFO reset, ordinary start, recovery and four-cycle zero gate";
    std.env.finish;
  end process;
end architecture;
