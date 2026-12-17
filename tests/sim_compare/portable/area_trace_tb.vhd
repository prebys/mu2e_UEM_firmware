-- Portable VHDL-93. The trace contains every asserted output, including latency.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;
library common;
use common.TextUtil.to_hstring;

entity area_trace_tb is end entity;

architecture test of area_trace_tb is
  signal clk, rst, gate, height_wr, area_wr : std_logic := '0';
  signal height : std_logic_vector(63 downto 0);
  signal area, threshold : std_logic_vector(31 downto 0);
  type sample_lanes is array(0 to 3) of std_logic_vector(15 downto 0);
  signal sample : sample_lanes := (others => (others => '0'));

  function triangle(position, start, scale : integer) return integer is
    variable offset : integer := position - start;
  begin
    if offset < 0 or offset > 24 then return 0; end if;
    return -scale * (10000 + (12 - abs(12 - offset)) * 500);
  end function;
begin
  dut : entity work.sumarea_module port map (
    rst => rst, clk_a => clk, inwr => gate, startplus => '0',
    datain_org0 => sample(0), datain_org1 => sample(1),
    datain_org2 => sample(2), datain_org3 => sample(3), ithr => threshold,
    inbusy => '0', clk_b => clk, wrdata => open, outevent_number => open,
    sumpeak_out => open, orst => open, owr_peak_sum => area_wr, dout_sum => area,
    owr_peak_height => height_wr, dout_height => height);

  stimulus : process
    file trace : text open write_mode is "trace.csv";
    variable row : line;
    variable position, value : integer;
  begin
    write(row, string'("cycle,kind,word"));
    writeline(trace, row);
    for tick in 0 to 255 loop
      if tick < 8 then rst <= '1'; else rst <= '0'; end if;
      if (tick >= 15 and tick < 128) or (tick >= 175 and tick < 240) then
        gate <= '1';
      else
        gate <= '0';
      end if;
      if tick < 150 then threshold <= std_logic_vector(to_signed(-8000,32));
      else threshold <= std_logic_vector(to_signed(-16000,32)); end if;

      for lane in 0 to 3 loop
        position := 4*tick + lane;
        -- Two accepted triangles in the first window; an out-of-gate triangle;
        -- then an accepted doubled triangle 25 clocks into the second window.
        value := triangle(position,4*40,1) + triangle(position,4*96,2)
               + triangle(position,4*140,2) + triangle(position,4*200,2);
        -- Exactly at the threshold, one below-threshold sample, then a pulse
        -- above the new negative threshold (each must produce no output).
        if tick >= 65 and tick < 73 then value := -8000; end if;
        if position = 4*84+1 then value := -24000; end if;
        if tick >= 222 and tick < 230 then value := -15000; end if;
        sample(lane) <= std_logic_vector(to_signed(value,16));
      end loop;
      wait for 2 ns;
      clk <= '1';
      wait for 2 ns;
      clk <= '0';
      if tick >= 8 then
        assert (height_wr = '0' or height_wr = '1') and (area_wr = '0' or area_wr = '1')
          report "unknown output strobe" severity failure;
        if height_wr = '1' then
          write(row,tick); write(row,string'(",height,")); write(row,to_hstring(height));
          writeline(trace,row);
        end if;
        if area_wr = '1' then
          write(row,tick); write(row,string'(",area,")); write(row,to_hstring(area));
          writeline(trace,row);
        end if;
      end if;
    end loop;
    file_close(trace);
    report "UEM_PORTABLE_AREA_COMPLETE" severity note;
    wait;
  end process;
end architecture;
