library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity trigger_cdc_tb is
  generic (phase_ps : natural := 300);
end entity;
architecture bench of trigger_cdc_tb is
  signal stream, core, pin, sampled, feedback, busy : std_logic := '0';
  signal count : unsigned(3 downto 0);
  signal delay : std_logic_vector(31 downto 0) := (others => '0');
  signal events : std_logic_vector(31 downto 0);
begin
  stream <= not stream after 4 ns;
  core <= transport not core after 2 ns when now > 0 ns else not core after 8 ns + phase_ps * 1 ps;
  stage : entity work.trigger_sample_stage port map (stream, pin, feedback, sampled);
  adc : entity work.adc_trigger port map (
    clk => core, adc_fd => x"0", ext_trig => sampled, mask => x"7f", pres => x"0000",
    delay => delay, trig => feedback, wrdata => open, wrdata_raw => open, outrst => open,
    ibusy => busy, outevn_number => events, algorithm => open, trigger_counter_out => count);

  process
    variable expected_events : natural := 2;
    variable expected_count : natural := 3;
    variable captured_feedback : boolean;
  begin
    -- Shift the ADC phase while holding the GMII phase fixed. A 1 ns external
    -- pulse wholly between GMII edges never reaches JESD.
    busy <= '1';
    wait until rising_edge(stream);
    wait for 1 ns; pin <= '1'; wait for 1 ns; pin <= '0'; wait for 24 ns;
    assert count = 0 and unsigned(events) = 0 report "narrow off-edge pulse captured" severity failure;

    -- Same width at a GMII sampling edge produces an 8 ns registered pulse.
    wait until falling_edge(stream);
    wait for 3500 ps; pin <= '1'; wait for 1 ns; pin <= '0';
    assert sampled = '1' report "pin pulse not sampled by stream clock" severity failure;
    wait for 6800 ps;
    assert sampled = '1' and count = 1 report "registered pulse did not reach JESD" severity failure;
    wait for 1 ns;
    assert sampled = '0' and unsigned(events) = 0 report "busy pulse was not suppressed" severity failure;

    -- Exercise the actual feedback wire with a wide external pulse. Its low
    -- interval spans both clock domains before the next external assertion.
    busy <= '0'; pin <= '1'; wait for 48 ns; pin <= '0'; wait for 32 ns;
    assert count = 2 and unsigned(events) = 1 report "held pin or feedback generated extra events" severity failure;
    pin <= '1'; wait for 48 ns; pin <= '0'; wait for 32 ns;
    assert count = 3 and unsigned(events) = 2 report "two-domain path did not rearm" severity failure;
    -- For a delayed readout, the pin is already low when the JESD-domain trigger
    -- returns to the OR gate. The 4 ns feedback pulse can hit or miss GMII.
    for length in 1031 to 1032 loop
      delay <= std_logic_vector(to_unsigned(length, 32));
      busy <= '0';
      pin <= '1'; wait for 24 ns; pin <= '0';
      wait until rising_edge(feedback) for 5 us;
      expected_count := expected_count + 1;
      assert feedback = '1' and count = expected_count report "delayed feedback pulse missing" severity failure;
      captured_feedback := stream = '0'; -- next GMII rising edge is within 4 ns
      busy <= '1';  -- expose recognition independently of a subsequent readout
      wait for 32 ns;
      if captured_feedback then
        expected_count := expected_count + 1;
      end if;
      assert count = expected_count report "delayed feedback sampling mismatch" severity failure;
      expected_events := expected_events + 1;
      assert unsigned(events) = expected_events report "delayed event accounting mismatch" severity failure;
      report "Delayed feedback recognized at length " & natural'image(length) & ": " & boolean'image(captured_feedback);
    end loop;
    report "PASS ideal GMII/JESD sampling and feedback with core phase " & natural'image(phase_ps) & " ps";
    std.env.finish;
    wait;
  end process;
end architecture;
