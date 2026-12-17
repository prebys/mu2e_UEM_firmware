-- Exercise the normal peakfinding lane permutation, FIFO models and reader.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

entity recycled_tb is
  generic (phase_ps : natural := 4000; rearm_ticks : natural := 0);
end entity;
architecture test of recycled_tb is
  signal adc_clk, read_clk, gate, request, clear : std_logic := '0';
  signal reset : std_logic := '1';
  signal done, valid : std_logic;
  signal adc : std_logic_vector(63 downto 0);
  signal threshold, height_quota, area_quota, data : std_logic_vector(31 downto 0);
begin
  adc_clk <= not adc_clk after 2 ns;
  process
  begin
    wait for phase_ps * 1 ps;
    loop
      read_clk <= '1'; wait for 4 ns;
      read_clk <= '0'; wait for 4 ns;
    end loop;
  end process;
  dut : entity work.peakfinding
    generic map (use_recycled_v2 => true)
    port map (
      rst => reset, readout_reset => reset, clear_data => clear,
      clk_a => adc_clk, inwr => gate, datain1 => adc, inthr => threshold,
      clk_b => read_clk, inreq1 => request, ibusy => '0', intrig => '0',
      inpeakhigh_count => height_quota, inpeakarea_count => area_quota,
      outwr => valid, outdone => done, dout => data,
      peakvalue => open, sumvalue => open, outevn_number => open, outsumevn_number => open
    );

  process
    file stimulus : text open read_mode is "gates.txt";
    file results : text open write_mode is "readout.hex";
    variable row, packet : line;
    variable quartet : std_logic_vector(63 downto 0);
    variable groups, level, quota, abort_gate : integer;
    variable header_cycle : natural;
  begin
    wait for 40 ns;
    wait until falling_edge(adc_clk);
    reset <= '0';
    while not endfile(stimulus) loop
      readline(stimulus, row);
      read(row, groups);
      read(row, level);
      read(row, quota);
      read(row, abort_gate);
      threshold <= std_logic_vector(to_signed(level, 32));
      height_quota <= std_logic_vector(to_unsigned(2*quota-1, 32));
      area_quota <= std_logic_vector(to_unsigned(6*quota-1, 32));
      if rearm_ticks > 0 then
        -- Synthetic recovery. Both inputs change on falling ADC edges.
        -- Start sampling exactly rearm_ticks after clear releases.
        clear <= '1';
        wait for 32 ns;
        clear <= '0';
        wait for rearm_ticks * 4 ns;
      end if;
      for i in 1 to groups loop
        gate <= '1';
        readline(stimulus, row);
        hread(row, quartet);
        adc <= quartet;
        wait until falling_edge(adc_clk);
      end loop;
      gate <= '0';
      if groups = 0 or abort_gate = 1 then
        clear <= '1';
        wait for 16 ns;
        clear <= '0';
      end if;
      -- Keep the original early, one-clock request. It may now arrive
      -- while the detector tail or FIFO guard is still outstanding.
      wait for 64 ns;
      wait until falling_edge(read_clk);
      request <= '1';
      header_cycle := 0;
      -- Allow up to 40 clocks to the header for rapid rearm plus the
      -- 272 ns injected FULL stall. Bound packet service separately.
      for cycle in 1 to 40 loop
        wait until falling_edge(read_clk);
        request <= '0';
        if valid = '1' then
          header_cycle := cycle;
          hwrite(packet, data);
          exit;
        end if;
        assert done /= '1' report "done before header" severity failure;
      end loop;
      assert header_cycle > 0 report "lost request or stalled FIFO recovery" severity failure;
      report "HEADER_CYCLE " & integer'image(header_cycle);
      -- Preserve the original bound after the two request/header clocks.
      for cycle in 3 to 8*quota+32 loop
        wait until falling_edge(read_clk);
        if valid = '1' then hwrite(packet, data); end if;
        exit when done = '1';
      end loop;
      assert done = '1' report "reader timed out" severity failure;
      writeline(results, packet);
      wait until falling_edge(adc_clk);
    end loop;
    std.env.finish;
  end process;
end architecture;
