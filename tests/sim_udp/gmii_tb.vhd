library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

entity gmii_tb is
  generic (
    subevents : positive;
    heights, areas, raw_groups : natural;
    use_waveform : boolean := false;
    stall_at, expected_losses : natural := 0
  );
end entity;

architecture test of gmii_tb is
  subtype word_t is std_logic_vector(31 downto 0);
  type words_t is array (0 to 3) of word_t;
  type samples_t is array (0 to 3) of std_logic_vector(63 downto 0);
  type counts_t is array (0 to 3) of natural;
  signal clk, adc_clk : std_logic := '0';
  signal rst, fifo_rst : std_logic := '1';
  signal trigger, cfg, gate, sample_valid : std_logic := '0';
  signal adc_wren : std_logic_vector(0 to 3) := (others => '0');
  signal samples : samples_t := (others => (others => '0'));
  signal raw_sample : std_logic_vector(63 downto 0) := (others => '0');
  signal requests, writes, completions : std_logic_vector(0 to 3);
  signal channel_words : words_t;
  signal peak_req, peak_wr, peak_done, event_strobe, event_wren, event_finished : std_logic;
  signal peak_word, event_word, raw_word, threshold : word_t;
  signal ack, raw_on, raw_enabled, raw_busy, raw_request, raw_done, raw_valid : std_logic;
  signal hq, aq : std_logic_vector(8 downto 0);
  signal packet_available, packet_read, packet_req, packet_busy, tx_allowed, buffer_busy : std_logic;
  signal free, buffer_length, buffer_cksum, lost, ip_length : std_logic_vector(15 downto 0);
  signal buffer_byte, udp_byte, ip_byte, protocol, eth_byte, crc_byte, wire_byte : std_logic_vector(7 downto 0);
  signal source : std_logic_vector(15 downto 0);
  signal enable : std_logic_vector(3 downto 0);
  signal in_eth_header, in_ip_header, in_crc, in_ifg, txen : std_logic;
  constant saddr : word_t := x"C0000201";
  constant daddr : word_t := x"C0000202";
  signal packet_count, built_count, waits, finished : natural := 0;
  signal min_free : natural := 65535;

  function record_word(channel, gate_number, idx : natural; height : boolean) return word_t is
    variable prefix : natural := 16#20000000#;
  begin
    if height then
      prefix := 16#10000000#;
    end if;
    return std_logic_vector(to_unsigned(prefix + channel * 2**24 + gate_number * 2**20 + idx, 32));
  end function;
begin
  clk <= not clk after 4 ns;
  adc_clk <= not adc_clk after 2 ns;

  -- Stop the TX grant until the requested queue boundary. Remain stopped
  -- long enough for a second packet or a new gate to try to start.
  process
  begin
    if stall_at /= 0 then
      tx_allowed <= '0';
      wait until built_count = stall_at;
      wait for 40 us;
      assert buffer_busy = '1' and built_count = stall_at and packet_available = '1'
        report "producer ran past stall or descriptor ring aliased" severity failure;
      report "STALL packets " & integer'image(built_count) & " free " & integer'image(to_integer(unsigned(free)));
    end if;
    tx_allowed <= '1';
    wait;
  end process;

  raw_on <= '1' when raw_groups /= 0 else '0';
  waveform : entity work.uem_raw_readout
    port map (
      bus_clk => clk, adc_clk => adc_clk, readout_clk => clk, config_write => cfg,
      config_in => raw_on & "11" & x"0000" & std_logic_vector(to_unsigned(raw_groups, 10)) &
                   std_logic_vector(to_unsigned(2*heights-1, 9)) & std_logic_vector(to_unsigned(6*areas-1, 9)),
      config_status => open, adc_reset => rst, gate_accept => gate, sample_valid => sample_valid,
      channel0 => (others => '0'), channel1 => (others => '0'), channel2 => (others => '0'), channel3 => raw_sample,
      readout_reset => rst, request => raw_request, ready => not raw_busy,
      enabled => raw_enabled, height_quota => hq, area_quota => aq, valid => raw_valid, done => raw_done, data => raw_word
    );

  threshold <= x"fffffe0c" when use_waveform else (others => '0');
  channels : for channel in 0 to 3 generate
    peak : entity work.peakfinding
      port map (
        rst => fifo_rst, readout_reset => rst, clk_a => adc_clk, intrig => '0', inwr => adc_wren(channel),
        inreq1 => requests(channel), ibusy => '0', datain1 => samples(channel), inthr => threshold,
        inpeakhigh_count => std_logic_vector(resize(unsigned(hq), 32)),
        inpeakarea_count => std_logic_vector(resize(unsigned(aq), 32)), clk_b => clk,
        outdone => completions(channel), outwr => writes(channel), peakvalue => open,
        sumvalue => open, outevn_number => open, outsumevn_number => open, dout => channel_words(channel)
      );
  end generate;

  peaks : entity work.peakdata_stream
    port map (
      rst => rst, clk => clk, inreq => peak_req, inbusy => '0',
      outreq0 => requests(0), outreq1 => requests(1), outreq2 => requests(2), outreq3 => requests(3),
      inwr0 => writes(0), inwr1 => writes(1), inwr2 => writes(2), inwr3 => writes(3),
      indone0 => completions(0), indone1 => completions(1), indone2 => completions(2), indone3 => completions(3),
      datain0 => channel_words(0), datain1 => channel_words(1), datain2 => channel_words(2), datain3 => channel_words(3),
      outdone => peak_done, outwr => peak_wr, dout => peak_word
    );

  events : entity work.event_module
    generic map (hold_request => true)
    port map (
      rst => rst, clk => clk, intrig => trigger, inevntrig => (others => '0'),
      inevn_submax => std_logic_vector(to_unsigned(subevents - 1, 32)), inbusy => '0',
      outreq1 => raw_request, datain1 => raw_word, inwr1 => raw_valid, done1 => raw_done,
      outreq2 => peak_req, datain2 => peak_word, done2 => peak_done, inwr2 => peak_wr,
      outbusy1 => raw_busy, outbusy2 => open, oack => ack, wren => event_wren, dout => event_word,
      obusy => open, strobe => event_strobe, event_module_counter1 => open,
      event_module_counter2 => open, event_module_counter3 => open,
      event_finished => event_finished, raw_enabled => raw_enabled, packet_wait => buffer_busy
    );

  buffer_rtl : entity work.gbe_stream_buffer
    port map (
      rst => rst, clk_a => clk, wen_a => event_wren, din_a => event_word, strobe_a => event_strobe,
      busy => buffer_busy, clk_b => clk, dv_b => packet_available, dout_b => buffer_byte,
      rden_b => packet_read, strobe_b => open, cksum => buffer_cksum, length => buffer_length,
      free => free, lost => lost
    );

  packet : entity work.streampkt
    generic map (id => 8)
    port map (
      reset => rst, clk => clk, strobe => packet_available and tx_allowed and not (packet_busy or in_crc or in_ifg),
      busy => packet_busy, saddr => saddr, daddr => daddr, sport => x"2711", dport => x"2712",
      buffer_length => buffer_length, buffer_cksum => buffer_cksum, buffer_rden => packet_read,
      buffer_data => buffer_byte, arp_strobe => open, arptab_found => '1', arptab_missing => '0',
      issue_arp_request => open, protocol => protocol, length => ip_length, dout => udp_byte,
      request => packet_req, enable => enable
    );

  source <= (8 => packet_req, others => '0');
  ethernet : entity work.txether
    port map (
      reset => rst, clk => clk, saddr => x"020000000001", daddr => x"020000000002", sel => source,
      enable => enable, ip_header => in_ip_header, header => in_eth_header, crc => in_crc,
      ifg => in_ifg, din => wire_byte, dout => eth_byte, crc_out => crc_byte, txen => txen
    );
  ip : entity work.ipheader
    port map (rst, clk, in_ip_header, ip_length, protocol, saddr, daddr, ip_byte, open);
  wire_byte <= crc_byte when in_crc = '1' else eth_byte when in_eth_header = '1' else
    ip_byte when in_ip_header = '1' else udp_byte when enable = x"8" else x"00";

  capture : process (clk)
    file emitted : text open write_mode is "wire.hex";
    file produced : text open write_mode is "builder.hex";
    variable frame, payload : line;
    variable sending, writing : boolean := false;
  begin
    if rising_edge(clk) then
      if txen = '1' then
        hwrite(frame, wire_byte);
        sending := true;
      elsif sending then
        writeline(emitted, frame);
        packet_count <= packet_count + 1;
        sending := false;
      end if;
      if event_wren = '1' then
        assert writing or buffer_busy = '0' report "packet started without reservation" severity failure;
        hwrite(payload, event_word);
        writing := true;
      elsif event_strobe = '1' then
        assert writing report "empty packet" severity failure;
        writeline(produced, payload);
        built_count <= built_count + 1;
        writing := false;
      elsif buffer_busy = '1' and not writing and ack = '1' then
        waits <= waits + 1;
      end if;
      if event_finished = '1' then
        finished <= finished + 1;
      end if;
      if rst = '0' and unsigned(free) < min_free then
        min_free <= to_integer(unsigned(free));
      end if;
    end if;
  end process;

  stimulus : process
    file input : text open read_mode is "gates.txt";
    variable row : line;
    variable input_heights, input_areas : counts_t;
    variable gate_number : natural := 0;
    variable raw_lo : word_t;
    procedure inject(channel : natural; value : std_logic_vector(63 downto 0)) is
    begin
      wait until falling_edge(adc_clk);
      samples(channel) <= value;
      adc_wren(channel) <= '1';
    end procedure;

    -- The timing test supplies four chronological ADC quartets per line
    -- and binds the real sumarea_module in place of the record injector.
    procedure feed_samples is
      variable quartet : std_logic_vector(63 downto 0);
    begin
      fifo_rst <= '0';
      while not endfile(input) loop
        readline(input, row);
        for channel in 0 to 3 loop
          hread(row, quartet);
          -- Match the 32-bit half swap feeding peakfinding on the FMC.
          samples(channel) <= quartet(31 downto 0) & quartet(63 downto 32);
          if channel = 3 then raw_sample <= quartet; end if;
        end loop;
        adc_wren <= (others => '1');
        sample_valid <= '1';
        wait until falling_edge(adc_clk);
      end loop;
      adc_wren <= (others => '0');
      sample_valid <= '0';
      wait for 100 ns;
    end procedure;

    procedure feed_records is
    begin
      for i in 0 to raw_groups - 1 loop
        sample_valid <= '1';
        raw_lo := std_logic_vector(to_unsigned(gate_number * 65536 + i, 32));
        raw_sample <= (not raw_lo) & raw_lo;
        wait until falling_edge(adc_clk);
      end loop;
      sample_valid <= '0';
      wait for 100 ns;
      assert raw_enabled = raw_on and unsigned(hq) = 2*heights-1 and unsigned(aq) = 6*areas-1 severity failure;
      readline(input, row);
      for channel in 0 to 3 loop
        read(row, input_heights(channel));
        read(row, input_areas(channel));
      end loop;
      fifo_rst <= '0';
      for channel in 0 to 3 loop
        for i in 0 to input_heights(channel)-1 loop
          inject(channel, record_word(channel, gate_number, 2*i, true) &
                          record_word(channel, gate_number, 2*i+1, true));
        end loop;
        for i in 0 to 6*input_areas(channel)-1 loop
          inject(channel, record_word(channel, gate_number, i, false) & x"00000000");
        end loop;
        wait until falling_edge(adc_clk);
        adc_wren(channel) <= '0';
      end loop;
    end procedure;
  begin
    wait for 64 ns;
    wait until falling_edge(clk);
    rst <= '0';
    cfg <= '1';
    wait until falling_edge(clk);
    cfg <= '0';
    wait for 100 ns;
    while not endfile(input) loop
      gate_number := gate_number + 1;
      wait until falling_edge(adc_clk);
      gate <= '1';
      wait until falling_edge(adc_clk);
      gate <= '0';
      if use_waveform then
        feed_samples;
      else
        feed_records;
      end if;
      wait until falling_edge(clk);
      trigger <= '1';
      wait until ack = '1';
      wait until falling_edge(clk);
      trigger <= '0';
      wait until event_finished = '1';
      fifo_rst <= '1';
      wait for 100 ns;  -- do not wait for the transmitter between gates
    end loop;
    if packet_count < gate_number * subevents - expected_losses then
      wait until packet_count = gate_number * subevents - expected_losses;
    end if;
    wait for 2 us;
    assert finished = gate_number and built_count = gate_number * subevents severity failure;
    assert packet_available = '0' and packet_busy = '0' and buffer_busy = '0' and free = x"ffff"
      report "queue did not drain" severity failure;
    assert unsigned(lost) = expected_losses and min_free >= 3277 severity failure;
    assert stall_at = 0 or waits > 0 report "missed backpressure case" severity failure;
    report "FRAMES " & integer'image(packet_count) & " LOST " & integer'image(to_integer(unsigned(lost))) &
           " MIN_FREE " & integer'image(min_free) & " WAIT_CLOCKS " & integer'image(waits);
    std.env.finish;
  end process;

  watchdog : process
  begin
    wait for 40 ms;
    assert false report "timeout waiting for event completion or Ethernet drain" severity failure;
  end process;
end architecture;
