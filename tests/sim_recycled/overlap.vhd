-- Simulation only. The wrapper binds the real detector to the real serializer
-- and reader. It can extend only fifo_reset, never gate, ADC data or restart.
package overlap_settings is
  signal minimum_width, full_delay : time := 0 ns;
end package;

library ieee;
use ieee.std_logic_1164.all;
use work.overlap_settings.all;

architecture overlap of recycled_peak is
  signal original, extension : std_logic := '0';
begin
  core : entity work.recycled_peak(pipeline)
    port map (clk, rst, clear_fifo, inwr, sample0, sample1, sample2, sample3,
              threshold, original, height_valid, area_valid, height_word, area_frame);

  -- Stretch a short pulse but never shorten or invent one.
  process(original)
  begin
    if rising_edge(original) and minimum_width > 0 ns then
      extension <= '1', '0' after minimum_width;
    end if;
  end process;
  fifo_reset <= original or extension;

  -- Measure from the first sampled quartet, independently of the reset.
  -- Observe the detector BEFORE the height FULL mask and area serializer.
  -- Checking FIFO writes alone could miss an early result that was dropped.
  process(clk, height_valid, area_valid)
    variable last_valid : std_logic := '0';
    variable gate : natural := 0;
    procedure log(event : string) is
    begin
      report event & " " & integer'image(gate) & " " & integer'image(now / 1 ps);
    end procedure;
  begin
    if rising_edge(clk) then
      if inwr = '1' and last_valid = '0' then
        gate := gate + 1;
        log("GATE_START");
      end if;
      last_valid := inwr;
    end if;
    if rising_edge(height_valid) then log("HEIGHT_VALID"); end if;
    if rising_edge(area_valid) then log("AREA_VALID"); end if;
  end process;
end architecture;

-- Model an unavailable write port, including FULL feedback to the DUT.
-- The delay is a test stimulus, not a promise about vendor flag latency.
library ieee;
use ieee.std_logic_1164.all;
use work.overlap_settings.all;

architecture recovering of peakhigh_fifo is
  signal busy, queue_full : std_logic := '0';
begin
  queue : entity work.peakhigh_fifo(observed)
    port map (rst, wr_clk, queue_full, din, wr_en, rd_clk, empty, valid, dout, rd_en);
  busy <= '1' when rst = '1' else '0' after full_delay;
  full <= queue_full when full_delay = 0 ns else queue_full or busy;
  -- Check FULL at the interface seen by the producer. Counting these
  -- edges in the runner also detects an accidentally unbound model.
  process(rst, full)
    variable released : time := 0 ns;
  begin
    if falling_edge(rst) then
      released := now;
      if full_delay > 0 ns then assert full = '1' severity failure; end if;
    end if;
    if falling_edge(full) and full_delay > 0 ns then
      assert now - released = full_delay report "FULL delay mismatch" severity failure;
      report "FULL_READY " & integer'image((now - released) / 1 ns);
    end if;
  end process;
  process(wr_clk)
  begin
    if rising_edge(wr_clk) and full_delay > 0 ns and busy = '1' then
      assert wr_en = '0' report "write attempted during modeled recovery" severity failure;
    end if;
  end process;
end architecture;

entity overlap_tb is
  generic (minimum_ns, recovery_ns, phase_ps, rearm_ticks : natural);
end entity;

architecture test of overlap_tb is
begin
  work.overlap_settings.minimum_width <= minimum_ns * 1 ns;
  work.overlap_settings.full_delay <= recovery_ns * 1 ns;
  reader : entity work.recycled_tb generic map (phase_ps => phase_ps, rearm_ticks => rearm_ticks);
end architecture;
