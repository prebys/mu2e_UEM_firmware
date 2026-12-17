-- End-to-end stream control through the real bus, formatter, queue and GMII.
-- ADC words and an empty four-channel peak block are the test inputs.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;
library hep337dev;
use hep337dev.iobus.all;
use hep337dev.gbe.all;

entity stream_tb is
  generic (
    managed : boolean := true;
    phase_ps : positive := 500;
    adc_half_ps : positive := 2000;
    bus_half_ps : positive := 5000;
    streams : positive := 2;
    groups : natural := 64;
    subevents : positive := 5;
    burst : natural := 0;
    unresolved : boolean := false;
    races : boolean := false;
    race_delay : natural := 0
  );
end entity;

architecture test of stream_tb is
  subtype word is std_logic_vector(31 downto 0);
  constant destination : word := x"c0a828fa"; -- first entry in arptab
  constant ports : word := x"27112712";
  constant next_destination : word := x"c0a8287a"; -- third entry in arptab
  constant next_ports : word := x"3322beef";
  constant csr : word := x"c1000070";
  constant target : word := x"c1000074";
  constant udp_ports : word := x"c1000078";
  constant descriptor : word := x"c100007c";
  constant counters : word := x"c1000080";
  constant off : word := x"00000000";
  constant enabled : word := x"00010000";
  constant starting : word := x"00410000";
  constant stopping : word := x"00810000";
  constant conflict : word := x"00200000";
  constant status_mask : word := x"00e10000";
  constant empty_status : word := x"ffff0000";
  type phase_list is array (positive range <>) of time;
  constant offsets : phase_list := (1 ps, 25 ps, 125 ps, 250 ps, 500 ps, 1 ns, 1500 ps, 1900 ps);
  signal bus_clk, clk, adc_clk : std_logic := '0';
  signal bus_port : iobus_t := ('0', '0', '0', off, "1111", off);
  signal bus_ready, requested, active, pause_adc, txen, txerr : std_logic := '0';
  signal bus_out : word;
  signal txd : std_logic_vector(7 downto 0);
  signal writes, strobes, busy : std_logic_vector(streams-1 downto 0) := (others => '0');
  signal data : stream_data_array_t(streams-1 downto 0) := (others => off);
  signal free : stream_free_array_t(streams-1 downto 0);
  signal reset : std_logic := '1';
  signal pin, admission_enable, accepted, gate_done, sample_valid, gate_busy, gate_reset : std_logic := '0';
  signal readout_reset, readout_request, event_finished : std_logic := '0';
  signal delay : word;
  signal recognized, admitted, rejected : unsigned(31 downto 0);
  signal completed, raw_word, peak_word : word;
  signal raw_sample : std_logic_vector(63 downto 0);
  signal raw_on, raw_enabled, raw_done, raw_valid, raw_busy, raw_request, configure : std_logic := '0';
  signal peak_request, peak_valid, peak_done, previous_peak, stall : std_logic := '0';
  signal peak_index : natural range 0 to 35 := 35;
  signal adc_tick, frames, built, finished, waits, tails, starts : natural := 0;
  signal min_free : natural := 65535;

  function bits(n : natural) return word is
  begin
    return std_logic_vector(to_unsigned(n, 32));
  end function;

  function empty_peak(index : natural) return word is
  begin
    if index = 0 then return x"efefefef"; end if;
    if index >= 33 then return x"edededed"; end if;
    case (index-1) mod 8 is
      when 0 => return x"ee00eeee" or bits((3 - (index-1)/8) * 65536);
      when 1 => return x"aaaaaaaa";
      when 2 => return x"cccccccc";
      when 3 => return x"cececece";
      when 4 => return x"dddddddd";
      when 5 => return x"dededede";
      when 6 => return x"bbbbbbbb";
      when others => return x"ecececec";
    end case;
  end function;
begin
  bus_clk <= not bus_clk after bus_half_ps * 1 ps;
  -- Suppress complete ADC clocks to delay an acknowledgement without
  -- intervening in the controller or its synchronizer.
  process
  begin
    wait for adc_half_ps * 1 ps;
    if pause_adc = '0' then adc_clk <= '1'; end if;
    wait for adc_half_ps * 1 ps;
    adc_clk <= '0';
  end process;
  process
  begin
    wait for phase_ps * 1 ps;
    loop
      clk <= '1'; wait for 4 ns;
      clk <= '0'; wait for 4 ns;
    end loop;
  end process;

  ethernet : entity hep337dev.gbe_interface
    generic map (
      mac_address => "02:00:00:00:00:01", nstream => streams, experimental_gate_ack => managed
    )
    port map (
      busclk => bus_clk, iobus => bus_port, write_data => bus_out, iobus_ready => bus_ready,
      interrupt => open, reset_out => open, reset_done => '1', mmcm_locked => '1',
      jumpered_address => (others => '0'), gmii_clk => clk, gmii_txd => txd,
      gmii_tx_en => txen, gmii_tx_er => txerr, gmii_rxd => x"00", gmii_rx_dv => '0',
      gmii_rx_er => '0', udp_busy => open, gbe_stream_clka => open, gbe_stream_wren => writes,
      gbe_stream_strobe => strobes, gbe_stream_data => data, gbe_stream_busy => busy,
      gbe_stream_free => free, stream_requested => requested, stream_active_adc => active
    );

  managed_adc : if managed generate
    control : entity hep337dev.uem_stream_adc
      port map (
        clk => adc_clk, gate_reset => gate_reset, stream_requested => requested,
        gate_accept => accepted, gate_busy => gate_busy,
        admission_enable => admission_enable, stream_active_adc => active
      );
  end generate;
  legacy_adc : if not managed generate
    admission_enable <= '1';
    active <= '0';
  end generate;

  process (adc_clk)
  begin
    if rising_edge(adc_clk) then
      if managed and gate_reset = '0' then
        assert recognized = admitted + rejected severity failure;
        assert accepted = '0' or admission_enable = '1' severity failure;
        if accepted = '1' or admitted /= unsigned(completed) or admitted /= finished or
           (admitted /= 0 and gate_busy = '1') then
          assert active = '1' report "ADC released a live acquisition" severity failure;
        end if;
      end if;
      if accepted = '1' then
        adc_tick <= 0;
      elsif sample_valid = '1' then
        adc_tick <= adc_tick + 1;
      end if;
    end if;
  end process;

  delay <= bits(race_delay) when races else bits(maximum(256, groups));
  trigger : entity hep337dev.adc_trigger
    port map (
      clk => adc_clk, ext_trig => pin, adc_fd => "0000", mask => x"7f", pres => x"0000",
      delay => delay, ibusy => gate_busy, gate_reset => gate_reset, admission_enable => admission_enable,
      gate_accept => accepted, trig => gate_done, wrdata => sample_valid, wrdata_raw => open,
      outrst => open, outevn_number => completed, algorithm => open, trigger_counter_out => open,
      recognized_count => recognized, admitted_count => admitted, rejected_count => rejected
    );

  handoff : entity hep337dev.uem_gate_handoff
    port map (adc_clk, clk, reset, gate_done, event_finished, gate_busy, gate_reset,
              readout_reset, readout_request);

  raw_on <= '1' when groups > 0 else '0';
  raw_sample(31 downto 0) <= std_logic_vector(admitted(15 downto 0)) & std_logic_vector(to_unsigned(adc_tick, 16));
  raw_sample(63 downto 32) <= not raw_sample(31 downto 0);
  waveform : entity hep337dev.uem_raw_readout
    port map (
      bus_clk => bus_clk, adc_clk => adc_clk, readout_clk => clk, config_write => configure,
      config_in => raw_on & "11" & x"0000" & std_logic_vector(to_unsigned(groups, 10)) &
                   std_logic_vector(to_unsigned(1, 9)) & std_logic_vector(to_unsigned(5, 9)),
      config_status => open, adc_reset => gate_reset, gate_accept => accepted, sample_valid => sample_valid,
      channel0 => (others => '0'), channel1 => (others => '0'), channel2 => (others => '0'), channel3 => raw_sample,
      readout_reset => readout_reset, request => raw_request, ready => not raw_busy, enabled => raw_enabled,
      height_quota => open, area_quota => open, valid => raw_valid, done => raw_done, data => raw_word
    );

  formatter : entity hep337dev.event_module
    generic map (hold_request => true)
    port map (
      rst => readout_reset, clk => clk, intrig => readout_request, inevntrig => completed,
      inevn_submax => bits(subevents - 1), inbusy => '0',
      outreq1 => raw_request, datain1 => raw_word, inwr1 => raw_valid, done1 => raw_done,
      outreq2 => peak_request, datain2 => peak_word, done2 => peak_done, inwr2 => peak_valid,
      outbusy1 => raw_busy, outbusy2 => open, oack => open, wren => writes(0), dout => data(0),
      obusy => open, strobe => strobes(0), event_module_counter1 => open,
      event_module_counter2 => open, event_module_counter3 => open,
      event_finished => event_finished, raw_enabled => raw_enabled, packet_wait => busy(0) or stall
    );

  peak_word <= empty_peak(peak_index);
  peak_valid <= '1' when peak_index < 34 else '0';
  peak_done <= '1' when peak_index = 34 else '0';

  capture : process (clk)
    file emitted : text open write_mode is "wire.hex";
    file produced : text open write_mode is "builder.hex";
    variable frame, payload : line;
    variable sending : boolean := false;
  begin
    if rising_edge(clk) then
      previous_peak <= peak_request;
      if peak_request = '1' and previous_peak = '0' then
        peak_index <= 0;
      elsif peak_index < 35 then
        peak_index <= peak_index + 1;
      end if;
      if reset = '0' then
        assert txerr = '0' severity failure;
        if txen = '1' then
          hwrite(frame, txd);
          sending := true;
          if free(0) = x"ffff" then tails <= tails + 1; end if;
        elsif sending then
          writeline(emitted, frame);
          frames <= frames + 1;
          sending := false;
        end if;
        if writes(0) = '1' then
          hwrite(payload, data(0));
        elsif strobes(0) = '1' then
          writeline(produced, payload);
          built <= built + 1;
        elsif busy(0) = '1' then
          waits <= waits + 1;
        end if;
        if event_finished = '1' then finished <= finished + 1; end if;
        if unsigned(free(0)) < min_free then min_free <= to_integer(unsigned(free(0))); end if;
      end if;
    end if;
  end process;

  process (requested)
  begin
    if rising_edge(requested) then starts <= starts + 1; end if;
  end process;

  stimulus : process
    variable total : natural := 0;
    variable value : word;

    procedure poke(address, payload : word; cycles : positive := 1) is
    begin
      wait until falling_edge(bus_clk);
      bus_port <= ('1', '0', '1', address, "1111", payload);
      for i in 1 to cycles loop
        wait until falling_edge(bus_clk);
        assert bus_ready = '1' severity failure;
      end loop;
      bus_port <= ('0', '0', '0', off, "1111", off);
    end procedure;

    procedure peek(address : word; variable payload : out word) is
    begin
      wait until falling_edge(bus_clk);
      bus_port <= ('1', '1', '0', address, "1111", off);
      wait until falling_edge(bus_clk);
      assert bus_ready = '1' severity failure;
      payload := bus_out;
      bus_port <= ('0', '0', '0', off, "1111", off);
      if managed and address = csr then
        if payload(16) = '0' then
          assert payload(24 downto 22) = "000" and requested = '0' and active = '0' and
                 built = total * subevents and frames = built and finished = total and
                 free(0) = x"ffff" and txen = '0'
            report "stream reported stopped before event, queue and FCS drain" severity failure;
        else
          assert payload(23 downto 22) /= "11" severity failure;
        end if;
      end if;
    end procedure;

    procedure check(address, expected : word; mask : word := x"ffffffff") is
      variable payload : word;
    begin
      peek(address, payload);
      assert (payload and mask) = (expected and mask)
        report to_hstring(address) & " got " & to_hstring(payload) & " expected " & to_hstring(expected)
        severity failure;
    end procedure;

    procedure wait_stopped(error_flag : std_logic := '0') is
    begin
      loop
        peek(csr, value);
        assert value(21) = error_flag report "wrong rejection flag" severity failure;
        exit when value(16) = '0';
        assert value(23 downto 22) = "10" report "missing stop pending" severity failure;
      end loop;
      check(counters, empty_status);
      assert admitted = total and unsigned(completed) = total and recognized = admitted + rejected
        report "unexpected acquisition during stop" severity failure;
    end procedure;

    procedure start_stream is
    begin
      poke(csr, enabled);
      check(csr, starting, status_mask);
      loop
        peek(csr, value);
        exit when value(22) = '0';
      end loop;
      assert (value and status_mask) = enabled and requested = '1' and active = '1' and
             admission_enable = '1' severity failure;
    end procedure;

    procedure stop_stream(during_fcs : boolean := false) is
    begin
      poke(csr, off);
      if during_fcs then
        assert free(0) = x"ffff" and txen = '1'
          report "stop missed the last frame check sequence" severity failure;
      end if;
      check(csr, stopping, status_mask and not conflict);
    end procedure;

    procedure fire is
    begin
      pin <= '1';
      wait for 50 ns;
      pin <= '0';
      total := total + 1;
      assert admitted = total severity failure;
    end procedure;
  begin
    poke(x"c1000000", x"40000000");
    poke(x"c1000044", off);
    if unresolved then
      poke(x"c1000064", x"c0a82802");
      poke(target, x"c0a82802");
    else
      poke(x"c1000064", destination);
      poke(target, destination);
    end if;
    poke(udp_ports, ports);
    poke(x"c1000000", off);
    wait until falling_edge(bus_clk);
    configure <= '1';
    wait until falling_edge(bus_clk);
    configure <= '0';
    wait for 120 ns;
    reset <= '0';
    wait for 120 ns;
    check(csr, off, status_mask);
    check(counters, empty_status);

    if not managed then
      poke(csr, x"0003a55a");
      check(csr, x"0003a55a");
      poke(udp_ports, not ports);
      check(udp_ports, not ports);
      poke(udp_ports, ports);
      wait for 100 ns;
      fire;
      wait until frames = subevents;
      poke(csr, off);
      check(csr, off);
      check(counters, empty_status);
      report "PASS legacy CSR, endpoint writes and GMII stream";
      report "FRAMES " & integer'image(frames) & " LOST 0 MIN_FREE " & integer'image(min_free) &
             " WAIT_CLOCKS " & integer'image(waits);
      std.env.finish;
    end if;

    -- Stop before the GMII acknowledgement. No ADC request should escape.
    poke(csr, enabled);
    poke(csr, off);
    wait_stopped;
    assert starts = 0 severity failure;

    -- Stop during the ADC request. Complete the high handshake before low.
    pause_adc <= '1';
    poke(csr, enabled);
    wait until requested = '1';
    stop_stream;
    wait for 200 ns;
    check(csr, stopping, status_mask);
    assert requested = '1' and active = '0' severity failure;
    pause_adc <= '0';
    wait_stopped;
    assert starts = 1 severity failure;

    -- Repeated starts/stops are idempotent. A held, conflicting restart
    -- must be rejected even if it spans the entire remaining drain.
    start_stream;
    poke(csr, enabled);
    if streams = 2 then
      poke(csr, x"0003a55a");
      check(csr, x"0003a55a");
    end if;
    pause_adc <= '1';
    stop_stream;
    poke(csr, off);
    wait for 100 ns;
    assert requested = '0' and active = '1' severity failure;
    pause_adc <= '0';
    poke(csr, enabled, 100);
    wait_stopped('1');
    assert starts = 2 severity failure;
    poke(csr, off);
    check(csr, off, status_mask);

    start_stream;
    pause_adc <= '1';
    stop_stream;
    pause_adc <= '0';
    poke(udp_ports, not ports, 100);
    wait_stopped('1');
    check(udp_ports, ports);
    poke(udp_ports, ports);
    check(csr, off, status_mask);
    report "PASS cancellation during both start handshakes and held restart rejection";

    if races then
      -- The bus writes stop at +8 ns. Its synchronized low reaches the
      -- decision path at +14 ns. Sweep both sides of the first ADC sample,
      -- including +/-1 ps. Only the earlier edges are admitted at +14 ns.
      assert adc_half_ps = 2000 and bus_half_ps = 8000 severity failure;
      pin <= '1';
      wait for 50 ns;
      for trial in offsets'range loop
        for early in boolean loop
          start_stream;
          wait for 50 ns;
          assert admitted = total and recognized = total and rejected = 0
            report "a stopped high level triggered on restart" severity failure;
          pin <= '0';
          wait for 50 ns;
          wait until falling_edge(bus_clk);
          bus_port <= ('1', '0', '1', csr, "1111", off);
          if early then
            wait for 2 ns - offsets(trial);
          else
            wait for 2 ns + offsets(trial);
          end if;
          pin <= '1';
          wait until falling_edge(bus_clk);
          assert bus_ready = '1' and requested = '0' and admission_enable = '0' severity failure;
          bus_port <= ('0', '0', '0', off, "1111", off);
          if early then total := total + 1; end if;
          assert recognized = total and admitted = total and rejected = 0
            report "gate admitted on wrong side of stop" severity failure;
          wait_stopped;
          assert recognized = total and rejected = 0 severity failure;
        end loop;
      end loop;
      report "PASS 16 stop races across admission, held-high restart and delay " & integer'image(race_delay);
    elsif unresolved then
      start_stream;
      fire;
      stop_stream;
      wait for 30 us;
      check(csr, stopping or x"01000000", status_mask or x"01000000");
      check(descriptor, bits(164 + 16 + 8*groups), x"0000ffff");
      peek(counters, value);
      assert value(31 downto 16) = free(0) and value(31 downto 16) /= x"ffff" and value(15 downto 0) = x"0000" and
             finished = 1 and frames = 0 and active = '0' severity failure;
      report "PASS unresolved ARP holds stop pending with the entire queue retained";
      std.env.finish;
    elsif burst > 0 then
      start_stream;
      for gate in 1 to burst loop
        fire;
        if gate < burst then
          wait until falling_edge(adc_clk) and finished = gate and gate_busy = '0';
        end if;
      end loop;
      wait until falling_edge(clk) and busy(0) = '1';
      stop_stream;
      wait_stopped;
      assert waits > 0 severity failure;
      report "PASS stop during queue backpressure";
    else
      for phase in 0 to 7 loop
        if phase = 7 then
          -- A rejected endpoint change must be retried after full stop.
          poke(x"c1000064", next_destination);
          poke(target, next_destination);
          poke(udp_ports, next_ports);
        end if;
        start_stream;
        if phase = 1 then stall <= '1'; end if;
        fire;
        case phase is
          when 0 =>
            assert sample_valid = '1' severity failure;
            -- While enabled, a busy input remains a counted rejection.
            wait for 24 ns;
            pin <= '1'; wait for 50 ns; pin <= '0';
            assert recognized = total + 1 and admitted = total and rejected = 1 severity failure;
          when 1 => wait until readout_request = '1';
          when 2 =>
            if groups > 0 then
              wait until writes(0) = '1' and data(0) = x"52415731";
            else
              wait until writes(0) = '1' and data(0) = x"ffffffff";
            end if;
          when 3 => wait until writes(0) = '1' and data(0) = x"cccccccc";
          when 4 => wait until strobes(0) = '1';
          when 5 => wait until event_finished = '1';
          when 6 =>
            wait until frames = total * subevents - 1 and txen = '1';
            assert gate_busy = '0' and finished = total severity failure;
            poke(target, next_destination);
            poke(udp_ports, next_ports);
            check(csr, enabled or conflict, status_mask);
            check(target, destination);
            check(udp_ports, ports);
          when others => wait until built = total * subevents and free(0) = x"ffff" and txen = '1';
        end case;
        stop_stream(phase = 7);
        if phase = 0 then
          -- Disabled edges cause neither admissions nor busy rejections.
          assert admission_enable = '0' and active = '1' severity failure;
          pin <= '1'; wait for 50 ns; pin <= '0';
          assert recognized = total + 1 and admitted = total and rejected = 1 severity failure;
        elsif phase = 1 then
          wait for 200 ns;
          check(csr, stopping, status_mask);
          assert active = '1' and built = (total-1)*subevents severity failure;
          stall <= '0';
        elsif phase = 3 then
          poke(target, destination);
          poke(udp_ports, ports);
          check(csr, stopping, status_mask);
          poke(target, not destination);
          poke(udp_ports, not ports);
          check(target, destination);
          check(udp_ports, ports);
          check(csr, stopping or conflict, status_mask);
        elsif phase = 5 then
          poke(csr, enabled);
          check(csr, stopping or conflict, status_mask);
        end if;
        if phase = 3 or phase = 5 or phase = 6 then wait_stopped('1'); else wait_stopped; end if;
        report "PASS stop phase " & integer'image(phase) & " at packet " & integer'image(frames);
      end loop;
    end if;
    assert frames = total * subevents and min_free >= 3277 severity failure;
    -- A burst drains once. In the phase sweep each gate drains separately.
    if burst > 0 then
      assert tails >= 4 report "missing CRC after the queue emptied" severity failure;
    else
      assert tails = 4 * total report "missing final CRC bytes" severity failure;
    end if;
    report "FRAMES " & integer'image(frames) & " LOST 0 MIN_FREE " & integer'image(min_free) &
           " WAIT_CLOCKS " & integer'image(waits) & " TX_TAILS " & integer'image(tails);
    std.env.finish;
  end process;

  process
  begin
    wait for 5 ms;
    assert false report "timeout with " & integer'image(built) & " packets queued, " &
      integer'image(frames) & " transmitted" severity failure;
  end process;
end architecture;
