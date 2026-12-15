library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity raw_readout_tb is
  generic (phase_ps : positive := 500; timed : boolean := false);
end entity;

architecture test of raw_readout_tb is
  subtype word_t is std_logic_vector(31 downto 0);
  type word_array_t is array (natural range <>) of word_t;
  type count_array_t is array (natural range <>) of natural;
  constant peak_block : word_array_t := (x"efefefef", x"ee03eeee", x"1111ff90", x"edededed");

  signal adc_clk, bus_clk, readout_clk : std_logic := '0';
  signal reset : std_logic := '1';
  signal gate_accept, gate_done, sample_valid : std_logic := '0';
  signal manual_accept, manual_done, manual_valid, pin : std_logic := '0';
  signal delay, completed : word_t := (others => '0');
  signal recognized, admitted, rejected : unsigned(31 downto 0);
  signal gate_busy, gate_reset, readout_reset, readout_request, event_finished : std_logic;
  signal adc_tick, manual_tick : natural := 0;
  signal config_write, raw4 : std_logic := '0';
  signal config_in : std_logic_vector(46 downto 0) := (others => '0');
  signal config_status : std_logic_vector(3 downto 0);
  signal raw_enabled, raw_request, raw_valid, raw_done, raw_busy : std_logic;
  signal raw_word, peak_word : word_t;
  signal height_quota, area_quota : std_logic_vector(8 downto 0);
  signal peak_request, peak_done, peak_valid : std_logic;
  signal previous_peak_request : std_logic := '0';
  signal peak_cursor : natural range 0 to peak_block'length + 1 := peak_block'length + 1;
  signal inbusy, packet_wait : std_logic := '0';
  signal last_subevent : word_t := x"00000001";
  signal output_write, output_strobe : std_logic;
  signal output_word : word_t;
  signal writes, packets : natural := 0;
  signal sent : word_array_t(0 to 16383);
  signal packet_ends : count_array_t(0 to 127);

  function adc_samples(channel, tick : natural) return std_logic_vector is
    variable samples : std_logic_vector(63 downto 0);
  begin
    for lane in 0 to 3 loop
      samples(16 * lane + 15 downto 16 * lane) :=
        std_logic_vector(to_signed(-16001 + channel * 251 + tick * 13 + lane * 3, 16));
    end loop;
    return samples;
  end function;

  function u32(value : natural) return word_t is
  begin
    return std_logic_vector(to_unsigned(value, 32));
  end function;
begin
  adc_clk <= not adc_clk after 2 ns;
  bus_clk <= not bus_clk after 5 ns;
  process
  begin
    wait for 250 us;
    assert false report "raw formatter did not finish all gates" severity failure;
  end process;

  process
  begin
    wait for phase_ps * 1 ps;
    loop
      readout_clk <= '1'; wait for 4 ns;
      readout_clk <= '0'; wait for 4 ns;
    end loop;
  end process;

  gate : entity work.uem_gate_handoff
    port map (adc_clk, readout_clk, reset, gate_done, event_finished,
              gate_busy, gate_reset, readout_reset, readout_request);

  manual_gate : if not timed generate
    gate_accept <= manual_accept;
    gate_done <= manual_done;
    sample_valid <= manual_valid;
    adc_tick <= manual_tick;
  end generate;

  timed_gate : if timed generate
    acquisition : entity work.adc_trigger
      port map (
        clk => adc_clk, ext_trig => pin, adc_fd => "0000", mask => x"7f", pres => x"0000",
        delay => delay, ibusy => gate_busy, gate_reset => gate_reset, gate_accept => gate_accept,
        trig => gate_done, wrdata => sample_valid, wrdata_raw => open, outrst => open,
        outevn_number => completed, algorithm => open, trigger_counter_out => open,
        recognized_count => recognized, admitted_count => admitted, rejected_count => rejected
      );

    process (adc_clk)
    begin
      if rising_edge(adc_clk) then
        if gate_accept = '1' then
          adc_tick <= 0;
        elsif sample_valid = '1' then
          adc_tick <= adc_tick + 1;
        end if;
      end if;
    end process;
  end generate;

  waveform : entity work.uem_raw_readout
    port map (
      bus_clk => bus_clk, adc_clk => adc_clk, readout_clk => readout_clk,
      config_write => config_write, config_in => config_in, config_status => config_status,
      adc_reset => gate_reset, gate_accept => gate_accept, sample_valid => sample_valid,
      channel0 => adc_samples(0, adc_tick), channel1 => adc_samples(1, adc_tick),
      channel2 => adc_samples(2, adc_tick), channel3 => adc_samples(3, adc_tick),
      readout_reset => readout_reset, request => raw_request, ready => not raw_busy,
      enabled => raw_enabled, height_quota => height_quota, area_quota => area_quota,
      valid => raw_valid, done => raw_done, data => raw_word, raw4 => raw4
    );

  formatter : entity work.event_module
    generic map (hold_request => true)
    port map (
      rst => readout_reset, clk => readout_clk, intrig => readout_request,
      inevntrig => x"00000000", inevn_submax => last_subevent, inbusy => inbusy,
      outreq1 => raw_request, datain1 => raw_word, inwr1 => raw_valid, done1 => raw_done,
      outreq2 => peak_request, datain2 => peak_word, inwr2 => peak_valid, done2 => peak_done,
      outbusy1 => raw_busy, outbusy2 => open, oack => open, obusy => open,
      wren => output_write, dout => output_word, strobe => output_strobe,
      event_module_counter1 => open, event_module_counter2 => open, event_module_counter3 => open,
      event_finished => event_finished, raw_enabled => raw_enabled, packet_wait => packet_wait
    );

  peak_valid <= '1' when peak_cursor < peak_block'length else '0';
  peak_word <= peak_block(peak_cursor) when peak_cursor < peak_block'length else (others => '0');
  peak_done <= '1' when peak_cursor = peak_block'length else '0';
  process (readout_clk)
  begin
    if rising_edge(readout_clk) then
      previous_peak_request <= peak_request;
      if peak_request = '1' and previous_peak_request = '0' then
        peak_cursor <= 0;
      elsif peak_cursor <= peak_block'length then
        peak_cursor <= peak_cursor + 1;
      end if;

      if output_write = '1' then
        sent(writes) <= output_word;
        writes <= writes + 1;
      end if;
      if output_strobe = '1' then
        packet_ends(packets) <= writes;
        packets <= packets + 1;
      end if;
    end if;
  end process;

  process
    variable expected_word, expected_packet : natural := 0;

    procedure configure(enable : std_logic; channel, first_tick, groups, height, area : natural;
                        four : boolean := false) is
    begin
      wait until falling_edge(bus_clk);
      config_in <= enable & std_logic_vector(to_unsigned(channel, 2)) &
                   std_logic_vector(to_unsigned(first_tick, 16)) &
                   std_logic_vector(to_unsigned(groups, 10)) &
                   std_logic_vector(to_unsigned(height, 9)) &
                   std_logic_vector(to_unsigned(area, 9));
      config_write <= '1';
      raw4 <= '1' when four else '0';
      wait until falling_edge(bus_clk);
      config_write <= '0';
      raw4 <= '0'; -- only valid with the posted bus write
      assert config_status(3) = '1' report "configuration never became pending" severity failure;
      wait until config_status(3) = '0' for 1 us;
      assert config_status = ('0' & std_logic_vector(to_unsigned(channel, 2)) & enable)
        report "configuration did not settle" severity failure;
    end procedure;

    procedure accept_gate is
    begin
      assert gate_busy = '0' report "previous bank still busy" severity failure;
      wait until falling_edge(adc_clk);
      manual_accept <= '1';
      wait until falling_edge(adc_clk);
      manual_accept <= '0';
    end procedure;

    procedure send_samples(first_tick, count : natural) is
    begin
      for tick in first_tick to first_tick + count - 1 loop
        manual_tick <= tick;
        manual_valid <= '1';
        wait until falling_edge(adc_clk);
      end loop;
      manual_valid <= '0';
    end procedure;

    procedure finish_gate is
    begin
      manual_done <= '1';
      wait until falling_edge(adc_clk);
      manual_done <= '0';
      assert gate_busy = '1' report "completed gate did not reserve its buffer" severity failure;
    end procedure;

    procedure expect(value : word_t) is
    begin
      assert expected_word < writes and sent(expected_word) = value
        report "word " & natural'image(expected_word) & " expected " & to_hstring(value) &
               " got " & to_hstring(sent(expected_word)) severity failure;
      expected_word := expected_word + 1;
    end procedure;

    procedure check_event(enable : boolean; channel, first_tick, groups, height, area : natural;
                          four : boolean := false) is
      variable quartet : std_logic_vector(63 downto 0);
      variable last_channel : natural := channel;
    begin
      wait until gate_busy = '0' for 40 us;
      assert gate_busy = '0' report "event did not release the gate" severity failure;
      assert (raw_enabled = '1') = enable report "event changed raw mode after admission" severity failure;
      if enable then
        assert unsigned(height_quota) = height and unsigned(area_quota) = area
          report "packet quotas changed after admission" severity failure;
      end if;
      for subevent in 0 to 1 loop
        if subevent = 0 then
          expect(x"ffffffff");
        end if;
        expect(x"ffffff00");
        expect(x"f1f2f3f4");
        expect(x"fccccc00");
        expect(u32(subevent));
        expect(u32(expected_packet + 1));
        if enable and subevent = 0 then
          if four then
            assert channel = 0 severity failure;
            last_channel := 3;
            expect(x"52415734");
            expect(u32(groups * 65536 + 15));
          else
            expect(x"52415731");
            expect(u32(groups * 65536 + channel));
          end if;
          expect(u32(first_tick));
          for ch in channel to last_channel loop
            for index in 0 to groups - 1 loop
              quartet := adc_samples(ch, first_tick + index);
              expect(quartet(31 downto 0));
              expect(quartet(63 downto 32));
            end loop;
          end loop;
          expect(x"fefefefe");
        end if;
        for index in peak_block'range loop
          expect(peak_block(index));
        end loop;
        expect(x"fcfcfc00");
        if subevent = 1 then
          expect(x"fcfcfcfc");
        end if;
        assert packet_ends(expected_packet) = expected_word report "wrong packet boundary" severity failure;
        expected_packet := expected_packet + 1;
      end loop;
      assert writes = expected_word and packets = expected_packet
        report "unexpected words or packets after the event" severity failure;
    end procedure;

    procedure stall_raw_word(value : word_t) is
    begin
      wait until raw_valid = '1' and raw_word = value for 1 us;
      assert raw_valid = '1' and raw_word = value report "missing raw word before stall" severity failure;
      wait until falling_edge(readout_clk);
      inbusy <= '1';
      for cycle in 0 to 3 loop
        wait until falling_edge(readout_clk);
        assert raw_valid = '1' and raw_word = value and gate_busy = '1'
          report "raw word lost while consumer stalled" severity failure;
      end loop;
      inbusy <= '0';
    end procedure;

    variable total : natural := 0;
    procedure check_timed_gate(d, first_tick, limit : natural; four : boolean := false) is
      variable expected_groups : natural := 0;
      variable ch : natural := 3;
    begin
      -- Both modes use wrdata, not the legacy wrdata_raw indication. The
      -- two-stage timer holds wrdata across the transition and completion
      -- clocks. That yields d+2 valid quartets for d>0 and none for d=0.
      if d > 0 and first_tick < d + 2 then
        expected_groups := minimum(limit, d + 2 - first_tick);
      end if;
      if four then ch := 0; end if;
      configure('1', ch, first_tick, limit, 19, 59, four);
      assert gate_busy = '0' severity failure;
      delay <= u32(d);
      wait until falling_edge(adc_clk);
      pin <= '1';
      wait until falling_edge(adc_clk);
      pin <= '0';
      wait until gate_busy = '1' for 6 us;
      total := total + 1;
      assert gate_busy = '1' and recognized = total and admitted = total and
             rejected = 0 and completed = u32(total)
        report "gate did not complete for delay " & natural'image(d) severity failure;
      check_event(true, ch, first_tick, expected_groups, 19, 59, four);
    end procedure;

    variable stalled_sample : std_logic_vector(63 downto 0);
  begin
    wait for 100 ns;
    reset <= '0';
    wait for 100 ns;

    if timed then
      for d in 0 to 9 loop
        check_timed_gate(d, 0, 512);
        check_timed_gate(d, 3, 512);
        check_timed_gate(d, 65535, 1);
      end loop;
      for d in 509 to 512 loop check_timed_gate(d, 0, 512); end loop;
      for d in 1021 to 1025 loop check_timed_gate(d, 0, 512); end loop;
      check_timed_gate(0, 0, 512);
      check_timed_gate(1, 0, 512);
      report "PASS RAW1 timer " & natural'image(total) & " gates at phase " & natural'image(phase_ps);
      check_timed_gate(0, 0, 128, true);
      check_timed_gate(1, 0, 128, true);
      check_timed_gate(1, 2, 128, true);
      check_timed_gate(1, 3, 128, true);
      check_timed_gate(3, 65535, 1, true);
      check_timed_gate(125, 0, 128, true);
      check_timed_gate(126, 0, 128, true);
      check_timed_gate(127, 0, 128, true);
      report "PASS RAW4 timer, zero, one and 127..128 groups at phase " & natural'image(phase_ps);
      finish;
    end if;

    accept_gate;
    send_samples(0, 9);
    finish_gate;
    check_event(false, 0, 0, 0, 0, 0);

    configure('1', 3, 2, 6, 99, 299);
    accept_gate;
    send_samples(0, 3);
    configure('0', 1, 0, 2, 7, 13);
    wait until falling_edge(adc_clk);
    send_samples(3, 9);
    packet_wait <= '1';
    finish_gate;
    wait for 150 ns;
    assert writes = expected_word and packets = expected_packet and gate_busy = '1'
      report "formatter sent data before space was available" severity failure;
    packet_wait <= '0';
    stall_raw_word(x"52415731");
    stalled_sample := adc_samples(3, 3);
    stall_raw_word(stalled_sample(63 downto 32));
    stall_raw_word(x"fefefefe");
    check_event(true, 3, 2, 6, 99, 299);

    accept_gate;
    send_samples(0, 4);
    finish_gate;
    check_event(false, 0, 0, 0, 0, 0);

    configure('1', 1, 3, 10, 19, 59);
    accept_gate;
    send_samples(0, 5);
    finish_gate;
    check_event(true, 1, 3, 2, 19, 59);

    configure('1', 2, 65535, 1, 19, 59);
    accept_gate;
    send_samples(0, 5);
    finish_gate;
    check_event(true, 2, 65535, 0, 19, 59);

    configure('1', 0, 0, 512, 19, 59);
    accept_gate;
    send_samples(0, 512);
    finish_gate;
    check_event(true, 0, 0, 512, 19, 59);

    report "RAW1 formatter, gate latching, stalls, clipping, zero and 512 groups passed";

    -- Post the next RAW1 configuration in a gap between valid samples.
    -- This gate must still use its admitted mode, first tick and quotas.
    configure('1', 0, 2, 6, 49, 149, true);
    accept_gate;
    send_samples(0, 3);
    configure('1', 3, 1, 5, 19, 59);
    wait until falling_edge(adc_clk);
    send_samples(3, 9);
    finish_gate;
    stall_raw_word(x"52415734");
    stall_raw_word(x"0006000f");
    stall_raw_word(u32(2));
    for ch in 0 to 3 loop
      stalled_sample := adc_samples(ch, 2);
      stall_raw_word(stalled_sample(31 downto 0));
      stalled_sample := adc_samples(ch, 7);
      stall_raw_word(stalled_sample(63 downto 32));
    end loop;
    stall_raw_word(x"fefefefe");
    check_event(true, 0, 2, 6, 49, 149, true);
    accept_gate;
    send_samples(0, 7);
    finish_gate;
    check_event(true, 3, 1, 5, 19, 59);
    report "PASS RAW4 frozen window, stalls across all bank boundaries and RAW1 retry";
    finish;
  end process;
end architecture;
