-- Exercise the production bus decode, source selection, trigger, handoff and
-- formatter with an ideal clock buffer and an empty peak response.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

library hep337dev;
use hep337dev.iobus.all;

entity fmc_trigger_tb is
  generic (
    use_ack : boolean := true;
    build_id : natural := 1234;
    minor : natural := 11;
    data_format : natural := 2;
    features : natural := 255;
    use_recycled_v2 : boolean := false;
    use_sample_replay : boolean := false
  );
end entity;

architecture test of fmc_trigger_tb is
  subtype word is std_logic_vector(31 downto 0);
  signal adc_clk, eth_clk, bus_clk, fmc0, fmc1, amc, strobe : std_logic := '0';
  signal fd : std_logic_vector(3 downto 0) := "0000";
  signal bus_port : iobus_t := ('0', '0', '0', x"00000000", "1111", x"00000000");
  signal bus_out : word;
  signal bus_ready, stream_active : std_logic;
  signal stream_on : std_logic := '1';
  signal blocked : std_logic := '0';
  signal strobes, amc_edges : natural := 0;

  function bits(n : natural) return word is
  begin
    return std_logic_vector(to_unsigned(n, 32));
  end function;
begin
  adc_clk <= not adc_clk after 2 ns;
  eth_clk <= not eth_clk after 4 ns;
  bus_clk <= not bus_clk after 5 ns;

  dut : entity hep337dev.fmc228_interface
    generic map (experimental_gate_ack => use_ack, uem_build_id => build_id,
                 use_recycled_v2 => use_recycled_v2, use_sample_replay => use_sample_replay)
    port map (
      stream_requested => stream_on, stream_active_adc => stream_active,
      u => open, trig_in => fmc0, trig_in_card1 => fmc1, trig_out => open,
      clk20mhz => '0', bco => (others => '0'),
      lmk_cs => open, lmk_sclk => open, lmk_sdi => open, lmk_sdo => '0',
      lmk_sdio_dir => open, lmk_reset => open, lmk_sync => open, lmk_sysref_req => '0',
      lmk_sync_dir => open, lmk_clkoe => open, lmk_status_ld => "00",
      hmc_chip_en => open, hmc_ldo => '0', hmc_sck => open, hmc_sdi => open,
      hmc_sdo => '0', hmc_sen => open,
      adc_cs => open, adc_sck => open, adc_sdi => open, adc_sdo => "00",
      adc_spi_dir => open, adc_pdwn => open, adc_sync => open, adc_fd => fd,
      gte_refclk => adc_clk, sysref => "00", rx_p => x"00", rx_n => x"00",
      gbe_stream_clk => eth_clk, gbe_stream_wren => open, gbe_stream_busy => blocked,
      gbe_stream_strobe => strobe, gbe_stream_dout => open, gbe_stream_free => x"ffff",
      udp_busy => "00", adc_clk => open, adc_valid => open,
      adc_data0 => open, adc_data1 => open, adc_data2 => open, adc_data3 => open,
      amc_trig => amc, oack => open, busclk => bus_clk, iobus => bus_port,
      write_data => bus_out, iobus_ready => bus_ready,
      event_start_counter1 => x"0", event_start_counter2 => x"0", event_start_counter3 => x"0"
    );

  process (eth_clk)
    variable last_amc : std_logic := '0';
  begin
    if rising_edge(eth_clk) then
      if strobe = '1' then strobes <= strobes + 1; end if;
      if amc = '1' and last_amc = '0' then amc_edges <= amc_edges + 1; end if;
      last_amc := amc;
    end if;
  end process;

  process
    procedure poke(addr, value : word) is
    begin
      wait until falling_edge(bus_clk);
      bus_port <= ('1', '0', '1', addr, "1111", value);
      wait until falling_edge(bus_clk);
      assert bus_ready = '1' report "write not acknowledged" severity failure;
      bus_port <= ('0', '0', '0', addr, "1111", value);
      if addr /= x"cf00007c" then wait for 120 ns; end if;
    end procedure;

    procedure peek(addr, value : word; mask : word := x"ffffffff") is
    begin
      wait until falling_edge(bus_clk);
      bus_port <= ('1', '1', '0', addr, "1111", x"00000000");
      wait until falling_edge(bus_clk);
      assert bus_ready = '1' and (bus_out and mask) = (value and mask)
        report to_hstring(addr) & " got " & to_hstring(bus_out) & " expected " & to_hstring(value)
        severity failure;
      bus_port <= ('0', '0', '0', addr, "1111", x"00000000");
    end procedure;

    procedure read_only(addr, value : word) is
    begin
      peek(addr, value);
      poke(addr, not value);
      peek(addr, value);
    end procedure;

    procedure snapshot is
    begin
      poke(x"cf00007c", bits(1));
      peek(x"cf00007c", bits(5), bits(5));
      wait for 150 ns;
      peek(x"cf00007c", bits(6));
    end procedure;

    procedure counts(a, b, completed : natural) is
    begin
      peek(x"cf000080", bits(a + b));
      peek(x"cf000084", bits(a));
      peek(x"cf000088", bits(completed));
      peek(x"cf00008c", bits(completed));
      peek(x"cf000090", bits(5 * completed));
      peek(x"cf000094", bits(5 * completed));
      peek(x"cf000098", bits(completed));
      read_only(x"cf0000a4", bits(b));
    end procedure;
  begin
    wait for 120 ns;
    read_only(x"cf0000a8", x"55454d31");
    read_only(x"cf0000ac", bits(29 * 65536 + minor));
    read_only(x"cf0000b0", bits(build_id));
    read_only(x"cf0000b4", bits(data_format));
    if not use_ack then
      read_only(x"cf0000b8", bits(0));
      peek(x"cf00007c", bits(0));
      peek(x"cf00009c", x"f8f8f8f8");
      report "PASS legacy handoff advertises no ACK capabilities";
      stop;
      wait;
    end if;
    read_only(x"cf0000b8", bits(features));
    peek(x"cf0000bc", bits(0), bits(31));
    for i in 0 to 1025 loop
      poke(x"cf000044", bits(i));
      peek(x"cf000044", bits(i));
    end loop;
    poke(x"cf000044", bits(299999999));
    peek(x"cf000044", bits(299999999));
    poke(x"cf000044", bits(300000000));
    peek(x"cf000044", bits(300000000));
    peek(x"cf0000bc", bits(0), bits(31));
    poke(x"cf000044", bits(300000001));
    peek(x"cf000044", bits(300000000));
    peek(x"cf0000bc", bits(1), bits(1));
    poke(x"cf000044", bits(1022));
    poke(x"cf0000bc", bits(0));
    peek(x"cf0000bc", bits(1), bits(1));
    poke(x"cf0000bc", bits(1));
    peek(x"cf0000bc", bits(0), bits(31));
    poke(x"cf000044", x"ffffffff");
    peek(x"cf000044", bits(1022));
    peek(x"cf0000bc", bits(1), bits(1));
    poke(x"cf0000bc", bits(1));
    peek(x"cf0000bc", bits(0), bits(31));
    peek(x"cf00009c", x"52410000");
    peek(x"cf00007c", bits(4));
    peek(x"cf000078", bits(0));
    poke(x"cf000078", bits(1));
    peek(x"cf000078", bits(1));
    poke(x"cf00003c", x"0000007f");
    poke(x"cf000044", bits(25000));
    poke(x"cf00004c", bits(4));
    snapshot;
    counts(0, 0, 0);

    -- One gate, two genuine but busy external edges. The fourth AMC
    -- notification is gate completion, which must not feed the ADC input.
    fmc0 <= '1'; wait for 50 ns; fmc0 <= '0'; wait for 100 ns;
    fmc1 <= '1'; wait for 50 ns; fmc1 <= '0'; wait for 100 ns;
    fmc1 <= '1'; wait for 500 ns; fmc1 <= '0'; wait for 100 ns;
    counts(0, 0, 0);
    snapshot;
    counts(1, 1, 0);
    fmc1 <= '1'; wait for 50 ns; fmc1 <= '0'; wait for 102 us;
    counts(1, 1, 0);
    snapshot;
    counts(1, 2, 1);
    assert amc_edges = 4 and strobes = 5
      report "missing AMC input/completion or formatter strobe" severity failure;
    peek(x"cf000070", bits(3), bits(15));

    -- FE selects fast detect. Only its completion reaches the AMC side.
    poke(x"cf00003c", x"000000fe");
    wait for 100 ns;
    fd <= "1000"; wait for 100 ns;
    peek(x"cf000000", x"00800000", x"00f00000");
    fd <= "0000"; wait for 102 us;
    snapshot;
    counts(2, 2, 2);
    assert amc_edges = 5 and strobes = 10 severity failure;

    -- Check the original FMC0 path, low nibble carry, and new full-width
    -- accounting while a gate is active. Reset must discard only that gate.
    poke(x"cf00003c", x"0000007f");
    poke(x"cf000078", bits(0));
    wait for 100 ns;
    for n in 5 to 21 loop
      fmc0 <= '1'; wait for 50 ns; fmc0 <= '0'; wait for 100 ns;
      peek(x"cf000070", bits(n), bits(15));
    end loop;
    snapshot;
    counts(3, 18, 2);
    poke(x"cf000038", x"80000001");
    wait for 100 ns;
    poke(x"cf000038", x"00000001");
    wait for 100 ns;
    fmc0 <= '1'; wait for 500 ns; fmc0 <= '0'; wait for 102 us;
    snapshot;
    counts(4, 18, 3);
    assert strobes = 15 and amc_edges = 24 severity failure;
    -- Hold the first header, stop in Counting1, then try to change each
    -- active field. No write may take effect when the formatter resumes.
    blocked <= '1';
    fmc0 <= '1'; wait for 50 ns; fmc0 <= '0'; wait for 200 ns;
    stream_on <= '0';
    poke(x"cf000044", bits(1));
    poke(x"cf00004c", bits(0));
    poke(x"cf00003c", bits(255));
    poke(x"cf000078", bits(1));
    poke(x"cf000050", bits(100));
    poke(x"cf000048", bits(512));
    poke(x"cf00009c", bits(7));
    peek(x"cf0000bc", x"00000032");
    wait for 101 us;
    assert stream_active = '1' and strobes = 15 severity failure;
    snapshot;
    peek(x"cf000084", bits(5));
    peek(x"cf00008c", bits(3));
    peek(x"cf000098", bits(3));
    peek(x"cf000088", bits(4)); -- gate complete, header not yet sent
    poke(x"cf000054", bits(49));
    poke(x"cf000058", bits(149));
    peek(x"cf0000bc", x"00000032");
    blocked <= '0';
    wait until stream_active = '0' for 20 us;
    assert stream_active = '0' and strobes = 20 severity failure;
    wait for 100 ns;
    peek(x"cf0000bc", x"00000022");
    poke(x"cf0000bc", bits(2));
    peek(x"cf0000bc", bits(0), bits(31));
    peek(x"cf000044", bits(25000));
    peek(x"cf00004c", bits(4));
    peek(x"cf00003c", bits(127));
    peek(x"cf000078", bits(0));
    peek(x"cf000050", bits(0));
    peek(x"cf000048", bits(1));
    peek(x"cf00009c", x"52410000");
    peek(x"cf000054", bits(1));
    peek(x"cf000058", bits(5));
    snapshot;
    counts(5, 18, 4);

    -- Retry at idle. With the stream closed even an asserted input must
    -- not start a new gate or be reinterpreted as an edge on restart.
    poke(x"cf000044", bits(1));
    poke(x"cf00004c", bits(0));
    poke(x"cf000054", bits(49));
    poke(x"cf000058", bits(149));
    poke(x"cf000048", bits(512));
    poke(x"cf00009c", bits(7));
    peek(x"cf00009c", x"52410007");
    peek(x"cf0000bc", bits(0));
    fmc0 <= '1'; wait for 100 ns;
    stream_on <= '1'; wait for 400 ns;
    fmc0 <= '0'; wait for 100 ns;
    snapshot;
    counts(5, 18, 4);
    fmc0 <= '1'; wait for 50 ns; fmc0 <= '0'; wait for 6 us;
    snapshot;
    peek(x"cf000080", bits(24));
    peek(x"cf000084", bits(6));
    peek(x"cf000088", bits(5));
    peek(x"cf000098", bits(5));
    assert strobes = 21 severity failure;
    report "PASS frozen settings across gate and stalled header, pending stop, idle retry and one-tick RAW1 restart";
    report "PASS read-only identity (build " & natural'image(build_id) &
           "), both jacks, fast detect, AMC completion, frozen ADC counters and five subevents";
    stop;
    wait;
  end process;
end architecture;
