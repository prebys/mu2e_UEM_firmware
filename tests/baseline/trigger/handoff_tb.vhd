library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity handoff_tb is
  generic (
    phase_ps, gmii_period_ps, spacing_ps : positive;
    expected_readouts : natural
  );
end entity;

architecture test of handoff_tb is
  constant trigger_total : positive := 16;
  signal jesd, gmii, ext : std_logic := '0';
  signal rst : std_logic := '1';
  signal gate_done, gate_active, ev_busy, req2, writ, strobe : std_logic;
  signal done2, req_d : std_logic := '0';
  signal word_out, source_id : std_logic_vector(31 downto 0);
  signal completions, headers, trailers, strobes : natural := 0;
  signal first_done : time := 0 ns;
begin
  jesd <= not jesd after 2 ns;
  process begin
    wait for phase_ps * 1 ps;
    loop
      gmii <= '1'; wait for gmii_period_ps * 1 ps / 2;
      gmii <= '0'; wait for gmii_period_ps * 1 ps / 2;
    end loop;
  end process;

  trigger_dut : entity work.adc_trigger
    port map (clk => jesd, adc_fd => "0000", ext_trig => ext, mask => x"7F", pres => x"0000",
              delay => x"00000800", trig => gate_done, wrdata => gate_active, wrdata_raw => open,
              outrst => open, ibusy => ev_busy, outevn_number => source_id, algorithm => open, trigger_counter_out => open);
  event_dut : entity work.event_module
    port map (rst => rst, clk => gmii, intrig => gate_done, inevntrig => source_id,
              inevn_submax => x"00000000", inbusy => '0', outreq1 => open, datain1 => (others => '0'),
              inwr1 => '0', done1 => '0', outreq2 => req2, datain2 => (others => '0'), done2 => done2,
              inwr2 => '0', outbusy1 => open, outbusy2 => open, oack => open, wren => writ,
              dout => word_out, obusy => ev_busy, strobe => strobe,
              event_module_counter1 => open, event_module_counter2 => open, event_module_counter3 => open);

  -- One empty readout per accepted event. Return completion in the GMII clock domain.
  process (gmii) begin
    if rising_edge(gmii) then
      req_d <= req2;
      done2 <= req2 and not req_d;
      if writ = '1' and word_out = x"FFFFFFFF" then headers <= headers + 1; end if;
      if writ = '1' and word_out = x"FCFCFCFC" then trailers <= trailers + 1; end if;
      if strobe = '1' then strobes <= strobes + 1; end if;
    end if;
  end process;
  process (gate_done) is
    variable went_high : time := 0 ns;
  begin
    if rising_edge(gate_done) then
      if completions = 0 then first_done <= now; end if;
      went_high := now;
      completions <= completions + 1;
    elsif falling_edge(gate_done) then
      assert now - went_high = 4 ns report "unexpected completion width" severity failure;
    end if;
  end process;
  process begin
    wait for 129 ns; rst <= '0';
    wait for 870 ns;
    for i in 1 to trigger_total loop
      assert ev_busy = '0' and gate_active = '0' report "new input during acquisition or readout" severity failure;
      ext <= '1'; wait for 100 ns; ext <= '0'; wait for spacing_ps * 1 ps - 100 ns;
    end loop;
    assert completions = trigger_total and to_integer(unsigned(source_id)) = trigger_total report "unexpected source gate count" severity failure;
    assert headers = trailers and trailers = strobes report "truncated output event" severity failure;
    assert first_done = 9214 ns report "first source gate latency changed" severity failure;
    assert headers = expected_readouts
      report "phase-sweep output changed: expected " & natural'image(expected_readouts) &
             " readouts, observed " & natural'image(headers) severity failure;
    report "RESULT period_ps=" & integer'image(gmii_period_ps) & " first_rising_ps=" & integer'image(phase_ps) & " spacing_ps=" & integer'image(spacing_ps) & " first_completion=" & time'image(first_done) & " completed=" & integer'image(completions) & " headers=" & integer'image(headers) & " trailers=" & integer'image(trailers) & " strobes=" & integer'image(strobes);
    stop; wait;
  end process;
end architecture;
