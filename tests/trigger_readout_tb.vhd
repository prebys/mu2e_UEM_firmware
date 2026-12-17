library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity trigger_readout_tb is
  generic (
    use_ack : boolean := false;
    phase_ps : positive := 500;
    expected_readouts : natural := 16
  );
end entity;

architecture test of trigger_readout_tb is
  signal adc_clk, readout_clk, bus_clk : std_logic := '0';
  signal reset : std_logic := '1';
  signal input_trigger : std_logic := '0';
  signal gate_done, gate_busy, gate_reset, readout_reset, readout_request : std_logic;
  signal ev_busy, event_finished, peak_request, peak_done, previous_request : std_logic := '0';
  signal admit_readout, release_peak : std_logic := '1';
  signal wait_for_peak : std_logic := '0';
  signal recognized, admitted, rejected : unsigned(31 downto 0);
  signal completed : std_logic_vector(31 downto 0);
  signal event_counts, event_sample : std_logic_vector(127 downto 0);
  signal gate_sample : std_logic_vector(127 downto 0);
  signal snapshot_request : std_logic := '0';
  signal gate_ready, event_ready : std_logic;
begin
  adc_clk <= not adc_clk after 2 ns;
  bus_clk <= not bus_clk after 5 ns;
  process
  begin
    wait for phase_ps * 1 ps;
    loop
      readout_clk <= '1'; wait for 4 ns;
      readout_clk <= '0'; wait for 4 ns;
    end loop;
  end process;

  ack_mode : if use_ack generate
    handoff : entity work.uem_gate_handoff
      port map (adc_clk, readout_clk, reset, gate_done, event_finished,
                gate_busy, gate_reset, readout_reset, readout_request);
  end generate;

  legacy_mode : if not use_ack generate
    gate_busy <= ev_busy;
    gate_reset <= '0';
    readout_reset <= reset;
    readout_request <= gate_done;
  end generate;

  trigger_logic : entity work.adc_trigger
    port map (
      clk => adc_clk, adc_fd => "0000", ext_trig => input_trigger, mask => x"7f", pres => x"0000",
      delay => x"00000800", trig => gate_done, wrdata => open, wrdata_raw => open, outrst => open,
      ibusy => gate_busy, outevn_number => completed, algorithm => open, trigger_counter_out => open,
      recognized_count => recognized, admitted_count => admitted, rejected_count => rejected,
      gate_reset => gate_reset
    );

  formatter : entity work.event_module
    generic map (hold_request => use_ack)
    port map (
      rst => readout_reset, clk => readout_clk, intrig => readout_request, inevntrig => completed,
      inevn_submax => x"00000000", inbusy => not admit_readout, outreq1 => open,
      datain1 => (others => '0'), done1 => '0', inwr1 => '0', outreq2 => peak_request,
      datain2 => (others => '0'), done2 => peak_done, inwr2 => '0',
      outbusy1 => open, outbusy2 => open, oack => open, wren => open,
      dout => open, obusy => ev_busy, strobe => open,
      event_module_counter1 => open, event_module_counter2 => open, event_module_counter3 => open,
      diagnostic_counts => event_counts, event_finished => event_finished
    );

  process (readout_clk)
  begin
    if rising_edge(readout_clk) then
      peak_done <= '0';
      previous_request <= peak_request;
      if readout_reset = '1' then
        wait_for_peak <= '0';
        previous_request <= '0';
      elsif peak_request = '1' and previous_request = '0' then
        wait_for_peak <= '1';
      elsif wait_for_peak = '1' and release_peak = '1' then
        peak_done <= '1';
        wait_for_peak <= '0';
      end if;
    end if;
  end process;

  gate_counters : entity work.uem_counter_snapshot
    generic map (width => 128)
    port map (adc_clk, bus_clk, snapshot_request,
              std_logic_vector(rejected) & completed & std_logic_vector(admitted) & std_logic_vector(recognized),
              gate_ready, gate_sample);

  event_counters : entity work.uem_counter_snapshot
    generic map (width => 128)
    port map (readout_clk, bus_clk, snapshot_request, event_counts, event_ready, event_sample);

  process
    procedure fire is
    begin
      input_trigger <= '1'; wait for 100 ns;
      input_trigger <= '0';
    end procedure;

    procedure take_snapshot is
    begin
      wait until rising_edge(bus_clk);
      snapshot_request <= not snapshot_request;
      wait until gate_ready = '0' and event_ready = '0' for 100 ns;
      assert gate_ready = '0' and event_ready = '0' report "snapshot never became pending" severity failure;
      wait until gate_ready = '1' and event_ready = '1' for 200 ns;
      assert gate_ready = '1' and event_ready = '1' report "snapshot not acknowledged" severity failure;
      wait until rising_edge(bus_clk);
      assert unsigned(gate_sample(31 downto 0)) =
             unsigned(gate_sample(63 downto 32)) + unsigned(gate_sample(127 downto 96))
        report "snapshot lost a trigger decision" severity failure;
    end procedure;

    procedure expect_count(sample : std_logic_vector; index, count : natural) is
    begin
      assert unsigned(sample((index + 1) * 32 - 1 downto index * 32)) = count
        report "unexpected snapshot count at word " & natural'image(index) &
               " expected " & natural'image(count)
        severity failure;
    end procedure;
  begin
    wait for 129 ns;
    reset <= '0';
    wait for 870 ns;
    for shot in 1 to 16 loop
      fire;
      wait for 15_900 ns;
    end loop;
    take_snapshot;
    for index in 0 to 2 loop
      expect_count(gate_sample, index, 16);
    end loop;
    expect_count(gate_sample, 3, 0);
    for index in 0 to 3 loop
      expect_count(event_sample, index, expected_readouts);
    end loop;

    if use_ack then
      admit_readout <= '0';
      release_peak <= '0';
      fire;
      wait for 10 us;
      assert gate_busy = '1' and readout_request = '1' and ev_busy = '0'
        report "request was lost while readout was unavailable" severity failure;
      expect_count(gate_sample, 0, 16);
      expect_count(event_sample, 0, 16);
      take_snapshot;
      expect_count(gate_sample, 0, 17);
      expect_count(gate_sample, 2, 17);
      expect_count(event_sample, 0, 16);

      admit_readout <= '1';
      wait until wait_for_peak = '1' for 1 us;
      assert wait_for_peak = '1' and gate_busy = '1'
        report "pending request did not start or ack was sent before the event completed" severity failure;
      fire;
      wait for 10 us;
      take_snapshot;
      expect_count(gate_sample, 0, 18);
      expect_count(gate_sample, 1, 17);
      expect_count(gate_sample, 2, 17);
      expect_count(gate_sample, 3, 1);
      expect_count(event_sample, 0, 17);
      expect_count(event_sample, 3, 16);

      release_peak <= '1';
      wait until gate_busy = '0' for 1 us;
      assert gate_busy = '0' report "final strobe did not acknowledge the request" severity failure;
      fire;
      wait for 10 us;
      take_snapshot;
      expect_count(gate_sample, 2, 18);
      expect_count(event_sample, 0, 18);
      expect_count(event_sample, 3, 18);

      release_peak <= '0';
      fire;
      wait until wait_for_peak = '1' for 10 us;
      assert wait_for_peak = '1' and gate_busy = '1' report "expected a stalled event before reset" severity failure;
      reset <= '1';
      wait for 30 ns;
      reset <= '0';
      release_peak <= '1';
      wait for 200 ns;
      assert gate_busy = '0' and readout_request = '0' and ev_busy = '0'
        report "reset left a stale request or busy state" severity failure;
      take_snapshot;
      expect_count(event_sample, 0, 19);
      expect_count(event_sample, 3, 18);
      fire;
      wait for 10 us;
      take_snapshot;
      expect_count(gate_sample, 0, 21);
      expect_count(gate_sample, 1, 20);
      expect_count(gate_sample, 2, 20);
      expect_count(gate_sample, 3, 1);
      expect_count(event_sample, 0, 20);
      expect_count(event_sample, 3, 19);
    end if;
    report "trigger/readout and snapshot checks passed";
    stop;
    wait;
  end process;
end architecture;
