-- The FMC and GBE are the two live slaves on a shared production IO bus.
-- Only the processor stimulus, JESD samples, clock buffer and vendor FIFOs
-- are modeled. Stall adds a synthetic wait at a packet boundary.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

library hep337dev;
use hep337dev.iobus.all;
use hep337dev.gbe.all;

entity link_tb is
  generic (phase_ps : natural := 500; raw4_test : boolean := false;
           use_recycled_v2 : boolean := false;
           use_sample_replay : boolean := false;
           replay_test : boolean := false);
end entity;

architecture test of link_tb is
  subtype word is std_logic_vector(31 downto 0);
  constant zero : word := x"00000000";
  constant idle : iobus_t := ('0', '0', '0', zero, "1111", zero);
  constant csr : word := x"c1000070";
  constant stream_mask : word := x"00e10000";
  constant enabled : word := x"00010000";
  constant stopping : word := x"00810000";
  constant status : word := x"cf0000bc";
  constant gate : word := x"cf000044";
  constant raw : word := x"cf00009c";
  signal master : iobus_t := idle;
  signal slave : iobus_array_t(2 downto 0);
  signal slave_data : data_array_t(2 downto 0);
  signal slave_ready : ready_array_t(2 downto 0);
  signal rd : word;
  signal ready, stream_clk, requested, active, ack : std_logic;
  signal bus_clk, adc_clk, gmii_clk, spi_clk : std_logic := '0';
  signal fmc0, fmc1, stall, started : std_logic := '0';
  signal rx, rxn : std_logic_vector(7 downto 0) := x"00";
  signal fd : std_logic_vector(3 downto 0) := x"0";
  signal txen, txerr : std_logic;
  signal txd : std_logic_vector(7 downto 0);
  signal writes, strobes, busy, udp_busy, aborted : std_logic_vector(1 downto 0);
  signal payload : stream_data_array_t(1 downto 0);
  signal free : stream_free_array_t(1 downto 0);
  signal gates, frames, built, waits, tails : natural := 0;
  signal min_free : natural := 65535;

  function bits(n : natural) return word is
  begin
    return std_logic_vector(to_unsigned(n, 32));
  end function;
begin
  adc_clk <= not adc_clk after 2 ns;
  bus_clk <= not bus_clk after 5 ns;
  spi_clk <= not spi_clk after 25 ns;
  process
  begin
    wait for phase_ps * 1 ps;
    loop
      gmii_clk <= '1'; wait for 4 ns;
      gmii_clk <= '0'; wait for 4 ns;
    end loop;
  end process;

  slave_data(0) <= zero;
  slave_ready(0) <= '0';
  fabric : entity hep337dev.iobus_interface
    generic map (nslave => 3)
    port map (bus_clk, master, idle, rd, ready, slave, slave_data, slave_ready);

  aborted(1) <= '0';
  writes(1) <= '0';
  strobes(1) <= '0';
  payload(1) <= zero;
  ethernet : entity hep337dev.gbe_interface
    generic map (
      mac_address => "00:80:55:ec:00:0c", ip_address => "192.168.40.245",
      nstream => 2, experimental_gate_ack => true
    )
    port map (
      busclk => bus_clk, iobus => slave(1), write_data => slave_data(1), iobus_ready => slave_ready(1),
      interrupt => open, reset_out => open, reset_done => '1', mmcm_locked => '1',
      jumpered_address => (others => '0'), gmii_clk => gmii_clk, gmii_txd => txd,
      gmii_tx_en => txen, gmii_tx_er => txerr, gmii_rxd => x"00", gmii_rx_dv => '0',
      gmii_rx_er => '0', udp_busy => udp_busy, gbe_stream_clka => stream_clk,
      gbe_stream_abort => aborted, gbe_stream_wren => writes, gbe_stream_strobe => strobes, gbe_stream_data => payload,
      gbe_stream_busy => busy, gbe_stream_free => free,
      stream_requested => requested, stream_active_adc => active
    );

  fmc : entity hep337dev.fmc228_interface
    generic map (experimental_gate_ack => true, uem_build_id => 1234,
                 use_recycled_v2 => use_recycled_v2,
                 use_sample_replay => use_sample_replay)
    port map (
      stream_requested => requested, stream_active_adc => active,
      u => open, trig_in => fmc0, trig_in_card1 => fmc1, trig_out => open,
      clk20mhz => spi_clk, bco => (others => '0'),
      lmk_cs => open, lmk_sclk => open, lmk_sdi => open, lmk_sdo => '0',
      lmk_sdio_dir => open, lmk_reset => open, lmk_sync => open, lmk_sysref_req => '0',
      lmk_sync_dir => open, lmk_clkoe => open, lmk_status_ld => "00",
      hmc_chip_en => open, hmc_ldo => '0', hmc_sck => open, hmc_sdi => open,
      hmc_sdo => '0', hmc_sen => open, adc_cs => open, adc_sck => open, adc_sdi => open,
      adc_sdo => "00", adc_spi_dir => open, adc_pdwn => open, adc_sync => open, adc_fd => fd,
      gte_refclk => adc_clk, sysref => "10", rx_p => rx, rx_n => rxn,
      gbe_stream_clk => stream_clk, gbe_stream_wren => writes(0), gbe_stream_busy => busy(0) or stall,
      gbe_stream_abort => aborted(0), gbe_stream_strobe => strobes(0), gbe_stream_dout => payload(0), gbe_stream_free => free(0),
      udp_busy => udp_busy, adc_clk => open, adc_valid => open,
      adc_data0 => open, adc_data1 => open, adc_data2 => open, adc_data3 => open,
      amc_trig => open, oack => ack, busclk => bus_clk, iobus => slave(2),
      write_data => slave_data(2), iobus_ready => slave_ready(2),
      event_start_counter1 => x"0", event_start_counter2 => x"0", event_start_counter3 => x"0"
    );

  -- The first scheduled ADC sample is on edge eight after the rising input
  -- (two sync stages, qualifier, decision, reset and valid pipeline).
  samples : process
    variable code : std_logic_vector(7 downto 0);
    variable index : std_logic_vector(3 downto 0);
    procedure advance(n : positive) is
    begin
      for i in 1 to n loop wait until falling_edge(adc_clk); end loop;
    end procedure;
  begin
    wait on gates;
    report "GATE_START " & natural'image(gates) & " " & integer'image(now / 1 ps);
    if replay_test then
      -- Positive, changing live samples are distinct on all four inputs.
      advance(7);
      for tick in 0 to 127 loop
        code := std_logic_vector(to_unsigned(136 + tick mod 8, 8));
        rxn <= code(7 downto 4) & code(7 downto 4);
        rx <= code(3 downto 0) & code(3 downto 0);
        advance(1);
      end loop;
      rxn <= x"00";
      rx <= x"00";
    elsif raw4_test then
      advance(7);
      for tick in 0 to 127 loop
        code := std_logic_vector(to_unsigned(128 + tick, 8));
        rxn <= code(7 downto 4) & code(7 downto 4);
        rx <= code(3 downto 0) & code(3 downto 0);
        advance(1);
      end loop;
      rxn <= x"00";
      rx <= x"00";
      -- Fill both quotas on the long gate. Stagger the four channels
      -- so the peak timestamps independently identify their source.
      if gates = 1 then
        advance(32);
        for pulse in 0 to 24 loop
          for ch in 0 to 3 loop
            for step in 1 to 4 loop
              index := std_logic_vector(to_unsigned(step, 4));
              case ch is
                when 0 => rxn <= x"0" & index;
                when 1 => rx <= x"0" & index;
                when 2 => rxn <= index & x"0";
                when others => rx <= index & x"0";
              end case;
              advance(1);
            end loop;
            rx <= x"00";
            rxn <= x"00";
          end loop;
          advance(16);
        end loop;
      end if;
    else
      advance(7 + 18);
      for pulse in 0 to 4 loop
        for step in 1 to 4 loop
          rx(7 downto 4) <= std_logic_vector(to_unsigned(step, 4));
          advance(1);
        end loop;
        rx <= x"00";
        advance(28);
      end loop;
    end if;
  end process;

  capture : process (gmii_clk)
    file emitted : text open write_mode is "wire.hex";
    file produced : text open write_mode is "builder.hex";
    variable frame, packet : line;
    variable sending, writing : boolean := false;
  begin
    if rising_edge(gmii_clk) and started = '1' then
      assert txerr = '0' and not (writes(0) = '1' and strobes(0) = '1') severity failure;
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
        assert active = '1' and (writing or (busy(0) = '0' and stall = '0')) severity failure;
        hwrite(packet, payload(0));
        writing := true;
      elsif strobes(0) = '1' then
        assert active = '1' and writing severity failure;
        writeline(produced, packet);
        built <= built + 1;
        writing := false;
      elsif stall = '1' and ack = '1' then
        waits <= waits + 1;
      end if;
      if unsigned(free(0)) < min_free then min_free <= to_integer(unsigned(free(0))); end if;
    end if;
  end process;

  stimulus : process
    variable value : word;
    variable packets : natural := 0;

    procedure transfer(addr, data : word; wr : std_logic) is
    begin
      wait until falling_edge(bus_clk);
      master <= ('1', not wr, wr, addr, "1111", data);
      wait until falling_edge(bus_clk);
      assert ready = '1' and ((addr(31 downto 24) = x"cf" and slave_ready(2) = '1' and slave_ready(1) = '0') or
                             (addr(31 downto 24) = x"c1" and slave_ready(1) = '1' and slave_ready(2) = '0'))
        report "wrong IO bus acknowledgement " & to_hstring(addr) severity failure;
      master <= idle;
      value := rd;
    end procedure;

    procedure poke(addr, data : word) is
    begin
      transfer(addr, data, '1');
    end procedure;

    procedure check(addr, expected : word; mask : word := x"ffffffff") is
    begin
      transfer(addr, zero, '0');
      assert (value and mask) = (expected and mask)
        report to_hstring(addr) & " got " & to_hstring(value) & " expected " & to_hstring(expected)
        severity failure;
    end procedure;

    procedure settled(expected : word) is
    begin
      loop
        transfer(status, zero, '0');
        exit when value(3) = '0';
      end loop;
      assert value = expected report "configuration status " & to_hstring(value) &
        " expected " & to_hstring(expected) severity failure;
    end procedure;

    procedure setting(addr : word; n : natural) is
    begin
      poke(addr, bits(n));
      check(status, bits(8), bits(8));
      settled(zero);
      if addr = raw then check(addr, x"52410000" or bits(n)); else check(addr, bits(n)); end if;
    end procedure;

    procedure counts(admitted, rejected, complete, finished, n : natural) is
    begin
      poke(x"cf00007c", bits(1));
      check(x"cf00007c", bits(5), bits(5));
      loop
        transfer(x"cf00007c", zero, '0');
        exit when value = bits(6);
      end loop;
      check(x"cf000080", bits(admitted + rejected));
      check(x"cf000084", bits(admitted));
      check(x"cf000088", bits(complete));
      check(x"cf00008c", bits(finished));
      check(x"cf000090", bits(n));
      check(x"cf000094", bits(n));
      check(x"cf000098", bits(finished));
      check(x"cf0000a4", bits(rejected));
      -- The legacy AMC counter inputs are separate from this data path.
      check(x"cf000070", bits((n mod 16) * 16#1100000# + finished * 65536 +
            ((admitted + rejected) mod 16)), x"0fff000f");
      report "COUNTS admitted " & natural'image(admitted) & " rejected " & natural'image(rejected) &
             " completed " & natural'image(complete) & " formatted " & natural'image(finished);
    end procedure;

    procedure start_stream is
    begin
      poke(csr, enabled);
      check(csr, x"00410000", stream_mask);
      loop
        transfer(csr, zero, '0');
        exit when value(22) = '0';
      end loop;
      assert (value and stream_mask) = enabled and requested = '1' and active = '1' severity failure;
    end procedure;

    procedure stop_stream is
    begin
      poke(csr, zero);
      check(csr, stopping, stream_mask);
    end procedure;

    procedure drain(conflict : std_logic := '0') is
    begin
      loop
        transfer(csr, zero, '0');
        assert value(21) = conflict severity failure;
        exit when value(16) = '0';
        assert value(23 downto 22) = "10" severity failure;
      end loop;
      assert active = '0' and requested = '0' and value(24 downto 22) = "000" and
             free(0) = x"ffff" and built = packets and frames = built and txen = '0' and ack = '0'
        report "stream reported stopped before all subevents and CRC drained" severity failure;
      check(x"c1000080", x"ffff0000");
    end procedure;

    procedure fire(width : time) is
    begin
      wait until falling_edge(adc_clk);
      fmc1 <= '1', '0' after width;
      gates <= gates + 1;
      packets := packets + 5;
    end procedure;

    procedure self_trigger(subevents : positive := 1) is
    begin
      wait until falling_edge(adc_clk);
      fd <= x"8", x"0" after 50 ns;
      gates <= gates + 1;
      packets := packets + subevents;
    end procedure;

    procedure disarm is
    begin
      poke(raw, zero);
      check(raw, x"52410019"); -- pending overlays committed mode 0x11
      settled(zero);
      check(raw, x"52410000");
    end procedure;

    procedure exercise_replay is
      constant control : word := x"cf0000c0";
      constant upload : word := x"cf0000c4";
      constant crc : word := x"cf0000d0";
      file image : text open read_mode is "upload.hex";
      variable line_in : line;
      variable reg, payload, expected_crc : word;
    begin
      setting(x"cf00003c", 16#fe#);
      setting(x"cf00004c", 0);
      setting(x"cf000050", 16#ff9c#);
      setting(x"cf000054", 49);
      setting(x"cf000058", 149);
      setting(x"cf000048", 128);
      setting(raw, 16#11#);
      -- First four slots are valid. Check exact exhaustion, then one
      -- extra quartet into uninitialized slot 4. No implicit wrapping.
      setting(gate, 510);
      setting(control, 64);
      setting(control, 0);
      setting(gate, 511);
      poke(control, bits(64));
      settled(bits(36));
      check(control, zero);
      poke(status, bits(4));
      setting(gate, 126);

      for test in 0 to 6 loop
        if test < 4 then
          setting(control, test+64);
        elsif test = 4 then
          setting(control, 0);
          poke(upload, bits(63));
          check(upload, x"520003f1");
          check(x"cf0000d4", zero);
          check(x"cf0000d8", zero);
          poke(control, bits(127));
          settled(bits(36));
          check(control, zero);
          poke(status, bits(4));
          for i in 0 to 255 loop
            readline(image, line_in);
            hread(line_in, reg);
            hread(line_in, payload);
            poke(reg, payload);
            loop
              transfer(upload, zero, '0');
              exit when value(1) = '0';
            end loop;
            assert value(3 downto 0) = "0001" and unsigned(value(20 downto 12)) = i+1
              report "lost or rejected data half" severity failure;
          end loop;
          readline(image, line_in);
          hread(line_in, expected_crc);
          check(crc, expected_crc);
          poke(crc, expected_crc);
          check(upload, x"521003f0");
          check(x"cf0000d4", bits(15));
          check(x"cf0000d8", x"80000000");
          setting(control, 127);
        elsif test = 5 then
          -- Run through the blank and into the PMT preset. Observe the
          -- second half of the gate without resetting the peak timebase.
          setting(control, 0);
          setting(gate, 254);
          setting(raw, 0);
          setting(x"cf0000a0", 128);
          setting(raw, 16#11#);
          setting(control, 64);
        else
          setting(control, 0);
          setting(gate, 126);
          setting(raw, 0);
          setting(x"cf0000a0", 0);
          setting(raw, 16#11#);
        end if;

        if test = 0 then
          poke(gate, bits(127));
          settled(bits(36));
          check(gate, bits(126));
          poke(status, bits(4));
          poke(upload, zero);
          check(upload, x"5200000c");
        end if;
        start_stream;
        if test = 0 then
          -- An idle stream is still armed. Do not switch halfway through a run.
          poke(control, zero);
          settled(bits(34));
          check(control, bits(64));
          poke(status, bits(2));
        end if;
        self_trigger;
        wait until ack = '1';
        stop_stream;
        drain;
        counts(test+1, 0, test+1, test+1, test+1);
      end loop;
      check(control, zero);
      report "PASS replay presets and guarded mode changes";
      report "PASS host upload, CRC and RAW4";
      report "PASS live bypass after disarm";
    end procedure;

    procedure exercise_raw4 is
    begin
      setting(x"cf00003c", 16#fe#);
      setting(gate, 25000);
      setting(x"cf00004c", 0);
      setting(x"cf000050", 16#fe0c#);
      setting(x"cf000054", 49);
      setting(x"cf000058", 149);
      setting(x"cf0000a0", 0);
      setting(x"cf000048", 129);
      poke(raw, bits(16#11#));
      settled(bits(36));
      check(raw, x"52410000");
      poke(status, bits(4));
      setting(x"cf000048", 128);
      poke(raw, bits(16#13#)); -- selector bits are illegal with RAW4
      settled(bits(36));
      check(raw, x"52410000");
      poke(status, bits(4));
      setting(raw, 16#11#);
      start_stream;
      fmc0 <= '1', '0' after 50 ns;
      wait for 100 ns;
      counts(0, 0, 0, 0, 0);
      stall <= '1';
      self_trigger;
      wait for 1 us;
      fd <= x"1", x"0" after 50 ns; -- independent busy edge
      wait until ack = '1';
      wait for 200 ns;
      counts(1, 1, 1, 0, 0);
      poke(raw, zero);
      check(status, x"00000032");
      check(raw, x"52410011");
      assert waits > 0 and built = 0 and frames = 0 severity failure;
      stop_stream;
      stall <= '0';
      drain;
      counts(1, 1, 1, 1, 1);
      check(status, x"00000022");
      poke(status, bits(2));
      report "PASS FE RAW4 25000 ticks, one packet, 128 groups and 25/25 quotas per ADC";

      -- Three ticks yield five valid quartets. Skip two, retain three
      -- and send RAW4 only once even though there are two subevents.
      disarm;
      setting(x"cf0000a0", 2);
      setting(gate, 3);
      setting(x"cf00004c", 1);
      setting(raw, 16#11#);
      start_stream;
      self_trigger(2);
      wait until ack = '1';
      stop_stream;
      drain;
      counts(2, 1, 2, 2, 3);
      setting(gate, 0);
      setting(x"cf00004c", 0);
      start_stream;
      self_trigger;
      wait until ack = '1';
      stop_stream;
      drain;
      counts(3, 1, 3, 3, 4);
      report "PASS FE RAW4 clipped and empty gates, subevent zero only";

      disarm;
      setting(gate, 1);
      setting(x"cf0000a0", 0);
      setting(raw, 5); -- switch back to RAW1 on ADC2
      start_stream;
      self_trigger;
      wait until ack = '1';
      stop_stream;
      drain;
      counts(4, 1, 4, 4, 5);
      setting(raw, 0);
      report "PASS FE RAW1 restart after RAW4";
    end procedure;
  begin
    poke(x"c1000000", x"40000000");
    poke(x"c1000044", zero);
    poke(x"c1000064", x"c0a828fa");
    poke(x"c1000074", x"c0a828fa");
    poke(x"c1000078", x"27112712");
    poke(x"c1000000", zero);
    wait for 200 ns;
    started <= '1';
    check(x"cf0000a8", x"55454d31");
    if use_sample_replay then
      check(x"cf0000ac", x"001d000e");
      check(x"cf0000c0", zero);
      check(x"cf0000c4", x"52000000");
      check(x"cf0000d4", x"0000000f");
      check(x"cf0000d8", zero);
    elsif use_recycled_v2 then
      check(x"cf0000ac", x"001d000c");
    else
      check(x"cf0000ac", x"001d000b");
    end if;
    check(x"cf0000b0", bits(1234));
    check(x"cf0000b4", bits(2));
    if use_sample_replay then
      check(x"cf0000b8", bits(1023));
    else
      check(x"cf0000b8", bits(255));
    end if;
    check(status, zero);
    if raw4_test or replay_test then
      if replay_test then
        exercise_replay;
      else
        exercise_raw4;
      end if;
      report "FRAMES " & natural'image(frames) & " LOST 0 MIN_FREE " & natural'image(min_free) &
             " WAIT_CLOCKS " & natural'image(waits) & " TAIL_BYTES " & natural'image(tails);
      std.env.finish;
    end if;
    setting(x"cf000078", 1);
    setting(x"cf00003c", 127);
    setting(gate, 25000);
    setting(x"cf00004c", 4);
    setting(x"cf000050", 16#fe0c#);
    setting(x"cf000048", 192);
    setting(raw, 7);
    poke(x"cf00004c", bits(100));
    settled(bits(36));
    check(x"cf00004c", bits(4));
    poke(status, bits(4));
    check(status, bits(32));
    setting(x"cf00004c", 4);

    -- Disabled, ignored source and held-high restart must each be silent.
    fmc1 <= '1';
    wait for 100 ns;
    start_stream;
    wait for 100 ns;
    fmc1 <= '0';
    fmc0 <= '1', '0' after 50 ns;
    wait for 150 ns;
    stop_stream;
    drain;
    counts(0, 0, 0, 0, 0);

    -- The write is issued before busy has crossed back to the bus. The
    -- simultaneous gate wins and the ADC itself must reject the write.
    start_stream;
    fire(50 ns);
    poke(gate, bits(1));
    check(status, bits(8), bits(8));
    settled(x"00000032");
    check(gate, bits(25000));
    fmc1 <= '1', '0' after 500 ns;
    wait for 600 ns;
    counts(1, 1, 0, 0, 0);
    stop_stream;
    fmc1 <= '1', '0' after 50 ns;
    poke(x"cf00004c", zero);
    poke(raw, zero);
    poke(x"cf000050", zero);
    check(status, x"00000032");
    wait for 96 us;
    assert active = '1' and requested = '0' and built = 0 severity failure;
    check(csr, stopping, stream_mask);
    drain;
    counts(1, 1, 1, 1, 5);
    check(status, x"00000022");
    check(x"cf00004c", bits(4));
    check(raw, x"52410007");
    check(x"cf000050", x"0000fe0c");
    poke(status, bits(2));
    check(status, bits(32));
    report "PASS counting stop and ADC arbitration";

    -- Retry at idle with RAW1 off and two records per subevent. Hold the
    -- very first header after gate_done so no packet can yet start.
    setting(raw, 0);
    setting(x"cf000054", 3);
    setting(x"cf000058", 11);
    start_stream;
    stall <= '1';
    fire(500 ns);
    wait until ack = '1';
    fmc1 <= '1', '0' after 50 ns;
    wait for 100 ns;
    counts(2, 2, 2, 1, 5);
    check(status, bits(16));
    poke(x"cf000054", bits(99));
    poke(x"cf000058", bits(299));
    check(status, x"00000032");
    stop_stream;
    poke(csr, enabled);
    wait for 2 us;
    check(csr, x"00a10000", stream_mask);
    assert active = '1' and requested = '0' and built = 5 and frames = 5 and waits > 200 severity failure;
    stall <= '0';
    drain('1');
    check(x"cf000054", bits(3));
    check(x"cf000058", bits(11));
    check(status, x"00000022");
    poke(status, bits(2));
    poke(csr, zero);
    counts(2, 2, 2, 2, 10);
    report "PASS stalled header, busy rejection, pending stop and rejected restart";

    -- Fifty heights and areas, with 192 RAW1 groups, fits exactly at
    -- the configuration limit. Reject a one-group excess without enabling.
    setting(x"cf000054", 99);
    setting(x"cf000058", 299);
    setting(x"cf000048", 193);
    poke(raw, bits(7));
    settled(bits(36));
    check(raw, x"52410000");
    poke(status, bits(4));
    setting(x"cf000048", 192);
    setting(x"cf0000a0", 8);
    setting(raw, 7);
    start_stream;
    fire(50 ns);
    wait until built = 15;
    wait for 150 ns;
    check(status, zero);
    assert frames < built and active = '1' severity failure;
    fire(500 ns);
    wait until built = 16;
    stop_stream;
    drain;
    counts(4, 2, 4, 4, 20);
    check(status, zero);
    assert frames = 20 and tails >= 16 severity failure;
    report "PASS idle retry, new gate during GMII drain and stop between subevents";
    report "FRAMES " & natural'image(frames) & " LOST 0 MIN_FREE " & natural'image(min_free) &
           " WAIT_CLOCKS " & natural'image(waits) & " TAIL_BYTES " & natural'image(tails);
    std.env.finish;
  end process;

  process
  begin
    wait for 600 us;
    assert false report "timeout, built " & natural'image(built) & " frames " & natural'image(frames)
      severity failure;
  end process;
end architecture;
