library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

library hep337dev;
use hep337dev.iobus.all;

entity reader_tb is
  generic (
    scenario : string := "idle";
    phase_ps : natural := 500;
    reset_offset : natural := 12;
    retrigger_ns : natural := 100;
    gate_ticks : natural := 1024;
    quota : positive := 2;
    nsub : positive := 1;
    raw_groups : natural := 0;
    raw4 : boolean := false;
    reset_bank : natural range 0 to 3 := 0;
    retained : natural := 0;
    include_buffer : boolean := false;
    use_recycled_v2 : boolean := false
  );
end entity;

architecture test of reader_tb is
  subtype word is std_logic_vector(31 downto 0);
  signal adc_clk, eth_clk, bus_clk, fmc0, fmc1, amc, strobe : std_logic := '0';
  signal fd : std_logic_vector(3 downto 0) := "0000";
  signal bus_port : iobus_t := ('0', '0', '0', x"00000000", "1111", x"00000000");
  signal bus_out : word;
  signal bus_ready : std_logic;
  constant timeout : time := gate_ticks * 4 ns + nsub * quota * 320 ns + 25 us;
  signal strobes, events, aborts, discarded, committed, first_words : natural := 0;
  signal injected : boolean := false;
  signal abort_packet, fmt_wr, available, hold, buffer_rst : std_logic := '0';
  signal data : word;
  signal rx_p, rx_n : std_logic_vector(7 downto 0) := x"00";
  signal pkt_length, free, lost : std_logic_vector(15 downto 0);

  function bits(n : natural) return word is
  begin
    return std_logic_vector(to_unsigned(n, 32));
  end function;

  function choose(single, four : natural) return natural is
  begin
    if raw4 then return four; else return single; end if;
  end function;
  constant raw_mode : word := bits(choose(7, 16#11#));
  constant raw_stride : positive := choose(2, 8);
  type tags_t is array (0 to 3) of word;
  constant tags : tags_t := (x"00500050", x"00600060", x"00700070", x"00800080");
begin
  adc_clk <= not adc_clk after 2 ns;
  process
  begin
    wait for phase_ps * 1 ps;
    loop
      eth_clk <= '1'; wait for 4 ns;
      eth_clk <= '0'; wait for 4 ns;
    end loop;
  end process;
  bus_clk <= not bus_clk after 5 ns;

  dut : entity hep337dev.fmc228_interface
    generic map (experimental_gate_ack => true, use_recycled_v2 => use_recycled_v2,
                 use_sample_replay => use_recycled_v2)
    port map (
      u => open, trig_in => fmc0, trig_in_card1 => fmc1, trig_out => open,
      clk20mhz => '0', bco => (others => '0'),
      lmk_cs => open, lmk_sclk => open, lmk_sdi => open, lmk_sdo => '0',
      lmk_sdio_dir => open, lmk_reset => open, lmk_sync => open, lmk_sysref_req => '0',
      lmk_sync_dir => open, lmk_clkoe => open, lmk_status_ld => "00",
      hmc_chip_en => open, hmc_ldo => '0', hmc_sck => open, hmc_sdi => open,
      hmc_sdo => '0', hmc_sen => open,
      adc_cs => open, adc_sck => open, adc_sdi => open, adc_sdo => "00",
      adc_spi_dir => open, adc_pdwn => open, adc_sync => open, adc_fd => fd,
      gte_refclk => adc_clk, sysref => "00", rx_p => rx_p, rx_n => rx_n,
      stream_requested => '1', stream_active_adc => open,
      gbe_stream_clk => eth_clk, gbe_stream_wren => fmt_wr, gbe_stream_busy => hold,
      gbe_stream_strobe => strobe, gbe_stream_abort => abort_packet,
      gbe_stream_dout => data, gbe_stream_free => free,
      udp_busy => "00", adc_clk => open, adc_valid => open,
      adc_data0 => open, adc_data1 => open, adc_data2 => open, adc_data3 => open,
      amc_trig => amc, oack => open, busclk => bus_clk, iobus => bus_port,
      write_data => bus_out, iobus_ready => bus_ready,
      event_start_counter1 => x"0", event_start_counter2 => x"0", event_start_counter3 => x"0"
    );

  buffer_rst <= '1', '0' after 80 ns;
  observed : if include_buffer generate
    fifo : entity hep337dev.gbe_stream_buffer
      port map (
        rst => buffer_rst, clk_a => eth_clk, wen_a => fmt_wr, din_a => data,
        strobe_a => strobe, cancel_a => abort_packet,
        busy => hold, clk_b => eth_clk, dv_b => available, dout_b => open, rden_b => '0',
        strobe_b => open, cksum => open, length => pkt_length, free => free, lost => lost
      );
  end generate;
  bypass : if not include_buffer generate
    free <= x"ffff";
    hold <= '0';
  end generate;

  -- Count only published packets. A forced reset may discard a prefix
  -- but cannot retract a descriptor already visible to the transmitter.
  process (eth_clk)
    variable words, subevent, expected : natural := 0;
    variable captured : natural := raw_groups;
    variable last : word;
    variable got_height, got_area : boolean := false;
  begin
    if rising_edge(eth_clk) then
      if scenario = "zero" and events /= 0 then
        captured := 0;
      end if;
      assert not (strobe = '1' and fmt_wr = '1') report "write on strobe" severity failure;
      if abort_packet = '1' then
        assert strobe = '0' and fmt_wr = '0' report "abort and formatter outputs overlap" severity failure;
        aborts <= aborts + 1;
        if raw4 and scenario = "partial" then
          assert words > 9 + reset_bank*2*captured and words < 9 + (reset_bank+1)*2*captured
            report "reset missed intended ADC block" severity failure;
        end if;
        if words /= 0 then
          discarded <= discarded + 1;
        end if;
        words := 0;
        subevent := 0;
        got_height := false;
        got_area := false;
      elsif fmt_wr = '1' then
        if words = 0 then
          assert (subevent = 0 and data = x"ffffffff") or (subevent > 0 and data = x"ffffff00")
            report "missing first word" severity failure;
        end if;
        if raw_groups > 0 and subevent = 0 then
          case words is
            when 6 =>
              assert data = bits(choose(16#52415731#, 16#52415734#)) report "wrong raw marker" severity failure;
            when 7 =>
              assert data = bits(65536*captured + choose(3, 15)) report "wrong raw descriptor" severity failure;
            when 8 => assert data = bits(0) report "wrong first tick" severity failure;
            when others =>
              if not injected and words >= 9 and words < 9 + raw_stride*captured then
                assert data = x"00200020" report "old raw samples after recovery" severity failure;
              elsif words = 9 + raw_stride*captured then
                assert data = x"fefefefe" report "wrong raw trailer" severity failure;
              elsif words = 10 + raw_stride*captured then
                assert data = x"efefefef" report "wrong peak boundary" severity failure;
              end if;
          end case;
        end if;
        -- A second, deeper pulse exceeds the first gate's quota in the
        -- residue tests. It must not appear in the following empty gate.
        assert data /= x"0000cb44" and data /= x"1111cb44" report "stale peak record" severity failure;
        got_height := got_height or data = x"0000cf2c";
        got_area := got_area or data = x"1111cf2c";
        words := words + 1;
        last := data;
      elsif strobe = '1' then
        expected := 40;
        if subevent = 0 then
          expected := expected + 1;
          if injected then
            assert got_height and got_area report "first ADC3 record missing" severity failure;
            expected := expected + 8;
          end if;
          if raw_groups > 0 then
            expected := expected + 4 + raw_stride*captured;
          end if;
        end if;
        if subevent = nsub-1 then
          assert last = x"fcfcfcfc" severity failure;
          expected := expected + 1;
          events <= events + 1;
          subevent := 0;
        else
          assert last = x"fcfcfc00" severity failure;
          subevent := subevent + 1;
        end if;
        assert words = expected
          report "packet words " & integer'image(words) & " expected " & integer'image(expected) severity failure;
        if strobes = 0 then
          first_words <= words;
        end if;
        committed <= committed + words;
        strobes <= strobes + 1;
        words := 0;
        got_height := false;
        got_area := false;
      end if;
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
      -- Only profile writes use the ADC-domain acknowledgement. Do not
      -- stretch the recovery reset or the retrigger interval under test.
      if addr /= x"cf000038" and addr /= x"cf00007c" then wait for 120 ns; end if;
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

    variable stimulus : natural := 0;
    procedure mark_stimulus is
    begin
      stimulus := stimulus + 1;
      if use_recycled_v2 then
        report "RESET_CASE " & natural'image(stimulus);
      end if;
    end procedure;

    procedure fire is
    begin
      mark_stimulus;
      fmc0 <= '1';
      wait for 50 ns;
      fmc0 <= '0';
    end procedure;

    procedure pulse(depth : natural) is
    begin
      for i in 1 to 7 loop
        wait until falling_edge(adc_clk);
        rx_p(7 downto 4) <= std_logic_vector(to_unsigned(i + 8*depth, 4));
      end loop;
      wait until falling_edge(adc_clk);
      rx_p <= x"00";
    end procedure;

    procedure csr_reset is
    begin
      mark_stimulus;
      poke(x"cf000038", x"80000001");
      rx_n <= x"00";
      wait for 4 us;
      poke(x"cf000038", x"00000001");
    end procedure;

    procedure await_event(target : natural) is
    begin
      wait until events = target for timeout;
      assert events = target report "readout did not complete" severity failure;
      wait for 200 ns;
    end procedure;

    variable admitted, completed, finished : natural := 2;
    variable expected_aborts, expected_discards : natural := 0;
  begin
    wait for 120 ns;
    poke(x"cf00003c", x"0000007f");
    poke(x"cf000044", bits(gate_ticks));
    poke(x"cf00004c", bits(nsub-1));
    poke(x"cf000050", x"0000fe0c"); -- threshold -500
    poke(x"cf000054", bits(2*quota-1));
    poke(x"cf000058", bits(6*quota-1));
    if raw_groups > 0 then
      poke(x"cf000048", bits(raw_groups));
      poke(x"cf0000a0", bits(0));
      poke(x"cf00009c", raw_mode);
      wait for 150 ns;
      peek(x"cf00009c", x"52410000" or raw_mode);
    end if;
    if raw4 and (scenario = "acquiring" or scenario = "partial") then rx_n <= x"75"; end if;
    poke(x"cf000038", x"00000001");
    wait for 100 ns;
    fire;
    if gate_ticks > 150 then
      wait for 100 ns;
      pulse(0);
      injected <= true;
      if scenario = "zero" or scenario = "control" then
        wait for 120 ns;
        pulse(1);
      end if;
    end if;
    if scenario = "idle" then
      await_event(1);
      injected <= false;
      csr_reset;
      expected_aborts := 1;
      wait for 200 ns;
      fire;
      await_event(2);
      fire;
      await_event(3);
      admitted := 3;
      completed := 3;
      finished := 3;
    elsif scenario = "zero" or scenario = "control" then
      await_event(1);
      injected <= false;
      if scenario = "zero" then
        poke(x"cf000044", bits(0));
        peek(x"cf000044", bits(0));
      end if;
      wait for 100 ns;
      fire;
      await_event(2);
    else
      if scenario = "acquiring" then
        completed := 1;
      elsif scenario = "partial" or scenario = "committed" then
        wait until fmt_wr = '1' and data = x"ffffffff" for timeout;
        assert fmt_wr = '1' and data = x"ffffffff" report "readout never started" severity failure;
        if raw4 and scenario = "partial" then
          wait until fmt_wr = '1' and data = tags(reset_bank) for timeout;
          assert fmt_wr = '1' and data = tags(reset_bank) report "missing ADC tag" severity failure;
        end if;
        wait for reset_offset * 8 ns;
        if scenario = "partial" then
          expected_discards := 1;
        end if;
      else
        assert false report "unknown scenario" severity failure;
      end if;
      csr_reset;
      expected_aborts := 1;
      injected <= false;
      assert strobes = retained report "wrong pre-reset packet count" severity failure;
      finished := events + 1;
      wait for retrigger_ns * 1 ns;
      fire;
      await_event(finished);
      assert strobes = retained + nsub report "wrong recovered packet count" severity failure;
    end if;

    assert aborts = expected_aborts and discarded = expected_discards
      report "unexpected abort or partial packet count" severity failure;
    if include_buffer then
      assert available = '1' and unsigned(pkt_length) = 4*first_words report "first descriptor changed" severity failure;
      assert unsigned(free) = 65535-committed report "orphaned words or lost committed data" severity failure;
      assert unsigned(lost) = expected_discards report "wrong loss count" severity failure;
    end if;
    poke(x"cf00007c", bits(1));
    wait for 150 ns;
    peek(x"cf00007c", bits(6), bits(7));
    peek(x"cf000080", bits(admitted));
    peek(x"cf000084", bits(admitted));
    peek(x"cf000088", bits(completed));
    peek(x"cf000098", bits(finished));
    peek(x"cf0000a4", bits(0));
    report "PASS " & scenario & " packets " & integer'image(strobes) &
           " committed words " & integer'image(committed) & " discarded " & integer'image(discarded);
    stop;
    wait;
  end process;
end architecture;
