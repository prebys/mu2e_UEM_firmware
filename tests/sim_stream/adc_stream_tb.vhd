-- Place handoff and configuration edges at ADC clock boundaries that are
-- difficult to target using only host commands in the full Ethernet test.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library hep337dev;

entity adc_stream_tb is
end entity;

architecture test of adc_stream_tb is
  signal clk, request, busy, accepted, enabled, active : std_logic := '0';
  signal reset, config_ready : std_logic := '1';
  signal pin0, pin1, selection, done, valid : std_logic := '0';
  signal fd : std_logic_vector(3 downto 0) := "0000";
  signal mask : std_logic_vector(7 downto 0) := x"7f";
  signal delay, completed : std_logic_vector(31 downto 0) := (others => '0');
  signal recognized, admitted, rejected : unsigned(31 downto 0);
begin
  clk <= not clk after 2 ns;

  control : entity hep337dev.uem_stream_adc
    port map (
      clk => clk, gate_reset => reset, stream_requested => request,
      gate_accept => accepted, gate_busy => busy,
      admission_enable => enabled, stream_active_adc => active
    );

  trigger : entity hep337dev.adc_trigger
    port map (
      clk => clk, ext_trig => pin0, ext_trig_card1 => pin1, ext_select => selection,
      adc_fd => fd, mask => mask, pres => x"0000", delay => delay, ibusy => busy,
      gate_reset => reset, admission_enable => enabled and config_ready, gate_accept => accepted,
      trig => done, wrdata => valid, wrdata_raw => open, outrst => open,
      outevn_number => completed, algorithm => open, trigger_counter_out => open,
      recognized_count => recognized, admitted_count => admitted, rejected_count => rejected
    );

  process
    procedure tick(n : positive := 1) is
    begin
      for i in 1 to n loop
        wait until falling_edge(clk);
        assert recognized = admitted + rejected severity failure;
        assert accepted = '0' or (enabled = '1' and config_ready = '1' and active = '1')
          report "admission without enable" severity failure;
        assert active = '1' or (valid = '0' and done = '0')
          report "active dropped before gate completion" severity failure;
      end loop;
    end procedure;

    procedure counts(gates, skips, completions : natural) is
    begin
      assert admitted = gates and rejected = skips and unsigned(completed) = completions
        report "unexpected decision or completion counts" severity failure;
    end procedure;

    procedure prepare_pulse(signal pin : out std_logic) is
    begin
      pin <= '1';
      tick;
      pin <= '0';
      tick(2);
    end procedure;
  begin
    -- A start while the ADC is reset cannot acknowledge until release.
    request <= '1';
    pin0 <= '1';
    tick(6);
    assert enabled = '0' and active = '0' severity failure;
    reset <= '0';
    tick(10);
    assert enabled = '1' and active = '1' severity failure;
    counts(0, 0, 0);
    pin0 <= '0';
    tick(6);

    -- A configuration inhibit arriving after qualification but before the
    -- decision cancels both recognition and admission, then needs a new low.
    prepare_pulse(pin0);
    assert accepted = '1' severity failure;
    config_ready <= '0';
    pin0 <= '1';
    wait for 1 ps;
    assert accepted = '0' severity failure;
    tick(5);
    config_ready <= '1';
    tick(8);
    counts(0, 0, 0);
    pin0 <= '0';
    tick(5);

    busy <= '1';
    prepare_pulse(pin0);
    tick;
    counts(0, 1, 0);
    busy <= '0';
    tick(5);

    -- Zero-delay completion, followed by a new gate accepted on the very
    -- first clock sampling busy low. The stop synchronizes on that edge too.
    prepare_pulse(pin0);
    assert accepted = '1' severity failure;
    tick;
    assert done = '1' and valid = '0' severity failure;
    counts(1, 1, 0);
    busy <= '1';
    tick(5);
    counts(1, 1, 1);
    delay <= x"00000007";
    pin0 <= '1'; tick;
    pin0 <= '0'; tick;
    request <= '0'; tick;
    assert accepted = '0' and enabled = '1' severity failure;
    busy <= '0';
    wait for 1 ps;
    assert accepted = '1' severity failure;
    tick;
    counts(2, 1, 1);
    assert active = '1' and enabled = '0' severity failure;
    for elapsed in 1 to 11 loop
      tick;
      assert active = '1' and enabled = '0' and
             (valid = '1') = (elapsed >= 3) and (done = '1') = (elapsed = 11)
        report "stop changed the admitted timer" severity failure;
    end loop;
    -- Even if the busy indication is late, a stop cannot acknowledge yet.
    prepare_pulse(pin0);
    tick(4);
    assert active = '1' severity failure;
    busy <= '1';
    tick(6);
    assert active = '1' and enabled = '0' severity failure;
    busy <= '0';
    tick;
    assert active = '0' severity failure;
    counts(2, 1, 2);

    -- Assert the pin just before active rises. Old synchronized lows must
    -- not rearm, even when a high was in flight at stream enable.
    request <= '1';
    tick(2);
    assert enabled = '0' severity failure;
    pin0 <= '1';
    tick(10);
    assert enabled = '1' severity failure;
    counts(2, 1, 2);
    pin0 <= '0';
    request <= '0';
    tick(6);

    -- The same policy applies to the non-external fast-detect source.
    mask <= x"fe";
    fd <= "0001";
    delay <= (others => '0');
    tick(6);
    request <= '1';
    tick(8);
    counts(2, 1, 2);
    fd <= "0000"; tick(5);
    prepare_pulse(fd(0));
    tick;
    assert done = '1' severity failure;
    busy <= '1';
    request <= '0';
    tick(5);
    assert active = '1' and enabled = '0' severity failure;
    busy <= '0'; tick(2);
    assert active = '0' severity failure;
    counts(3, 1, 3);

    -- Explicit software recovery is an abort. It preserves the cumulative
    -- decision and the open stream, but discards the interrupted handoff.
    mask <= x"7f";
    selection <= '1';
    delay <= x"00000014";
    request <= '1';
    tick(10);
    prepare_pulse(pin1);
    tick(6);
    assert valid = '1' severity failure;
    reset <= '1';
    pin1 <= '1';
    tick(4);
    assert active = '1' and enabled = '0' and valid = '0' and done = '0' severity failure;
    reset <= '0';
    tick(10);
    counts(4, 1, 3);
    request <= '0';
    tick(5);
    assert active = '0' and enabled = '0' severity failure;
    counts(4, 1, 3);
    report "PASS ADC disable, configuration inhibit, busy, first-idle acceptance, stop and explicit recovery";
    std.env.finish;
  end process;
end architecture;
