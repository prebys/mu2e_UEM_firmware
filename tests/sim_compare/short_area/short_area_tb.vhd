-- Each input row supplies reset, gate and the four signed lane samples at one clock.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;
library common;
use common.TextUtil.to_hstring;

entity short_area_tb is end;
architecture sim of short_area_tb is
  signal clk, rst, gate, height_wr, area_wr : std_logic := '0';
  signal height : std_logic_vector(63 downto 0);
  signal area : std_logic_vector(31 downto 0);
  type lanes is array(0 to 3) of std_logic_vector(15 downto 0);
  signal samples : lanes := (others => (others => '0'));
begin
  dut : entity work.sumarea_module port map (
    rst => rst, clk_a => clk, inwr => gate, startplus => '0',
    datain_org0 => samples(0), datain_org1 => samples(1),
    datain_org2 => samples(2), datain_org3 => samples(3),
    ithr => std_logic_vector(to_signed(-500,32)), inbusy => '0', clk_b => clk,
    wrdata => open, outevent_number => open, sumpeak_out => open, orst => open,
    owr_peak_sum => area_wr, dout_sum => area, owr_peak_height => height_wr,
    dout_height => height);

  process
    file stimulus : text open read_mode is "stimulus.txt";
    file trace : text open write_mode is "trace.csv";
    variable row : line;
    variable drive : integer range 0 to 1;
    variable sample : integer;
    variable tick : natural := 0;
  begin
    write(row,string'("cycle,kind,word"));
    writeline(trace,row);
    wait for 200 ns;  -- allow FPGA simulation primitives to finish startup
    while not endfile(stimulus) loop
      readline(stimulus,row);
      read(row,drive);
      if drive = 1 then rst <= '1'; else rst <= '0'; end if;
      read(row,drive);
      if drive = 1 then gate <= '1'; else gate <= '0'; end if;
      for lane in 0 to 3 loop
        read(row,sample); samples(lane) <= std_logic_vector(to_signed(sample,16));
      end loop;
      wait for 2 ns;
      clk <= '1';
      wait for 2 ns;
      clk <= '0';
      if tick >= 8 then
        assert (height_wr = '0' or height_wr = '1') and (area_wr = '0' or area_wr = '1')
          report "undefined write strobe" severity failure;
        if height_wr = '1' then
          write(row,tick); write(row,string'(",height,")); write(row,to_hstring(height));
          writeline(trace,row);
        end if;
        if area_wr = '1' then
          write(row,tick); write(row,string'(",area,")); write(row,to_hstring(area));
          writeline(trace,row);
        end if;
      end if;
      tick := tick+1;
    end loop;
    file_close(trace);
    report "SHORT_AREA_COMPLETE";
    wait;
  end process;
end architecture;
