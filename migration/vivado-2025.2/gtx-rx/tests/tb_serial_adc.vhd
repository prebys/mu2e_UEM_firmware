-- End-to-end digital link exercise. Four 10 Gb/s lanes, no ADC model.
library ieee;
use ieee.std_logic_1164.all;

entity tb_serial_adc is
end entity;

architecture test of tb_serial_adc is
  signal drp, refclk, core, request, start_ilas : std_logic := '0';
  signal wrong_sign : boolean := false;
  signal reset : std_logic := '1';
  signal reset_core : std_logic;
  signal lock, sync, busy, valid : std_logic;
  signal p, n : std_logic_vector(3 downto 0);
  signal offsets : std_logic_vector(31 downto 0);
  signal a, b : std_logic_vector(63 downto 0);
begin
  drp <= not drp after 5 ns;
  refclk <= not refclk after 2 ns;
  core <= transport refclk after 600 ps;
  n <= not p;
  reset_sync : entity work.uem_cgs_reset port map (core, reset, reset_core);
  dut : entity work.jesd204_adc
    port map (
      rxp_in => p, rxn_in => n, reset => reset, refclk => refclk,
      reset_core => reset_core,
      core_clk => core, clk => drp, qpll_lock => lock, jesd204_sysref => '0',
      enable_descrambler => '0', align_cgs => request, align_busy => busy,
      sync => sync, lane_sync => offsets, adc_dv => valid,
      adc_data_a => a, adc_data_b => b
    );

  serial : process
    subtype code_t is std_logic_vector(0 to 9);
    type group_t is array(0 to 3) of code_t;
    -- Disparity-neutral D21.5, D10.5, D21.2, D10.2 in wire order.
    constant samples : group_t := ("1010101010", "0101011010", "1010100101", "0101010101");
    procedure send(symbols : group_t) is
    begin
      for bit_index in code_t'range loop
        for lane in 0 to 3 loop
          p(lane) <= symbols(lane)(bit_index);
        end loop;
        wait for 100 ps;
      end loop;
    end procedure;
  begin
    while start_ilas = '0' loop
      send((others => "0011111010")); -- K28.5 RD-
      if wrong_sign then
        -- Lane 2 repeats the same legal K encoding, violating disparity
        -- while leaving its decoded bytes and K flags unchanged.
        send((2 => "0011111010", others => "1100000101"));
      else
        send((others => "1100000101")); -- K28.5 RD+
      end if;
    end loop;
    -- Only /R/ and /A/ are interpreted by UEM. /A/ reverses disparity.
    for mf in 0 to 3 loop
      if mf mod 2 = 0 then send((others => "0011110100"));
      else send((others => "1100001011")); end if;
      for i in 1 to 30 loop
        send(samples);
      end loop;
      if mf mod 2 = 0 then send((others => "0011110011"));
      else send((others => "1100001100")); end if;
    end loop;
    while start_ilas = '1' loop
      send(samples);
    end loop;
  end process;

  -- Pair these timestamps with the falling-edge Wizard TRACE samples.
  transitions : process(sync)
  begin
    if now > 0 ns then
      report "SYNC_PIN " & integer'image(now / 1 ps) & " " & std_logic'image(sync);
    end if;
  end process;

  stimulus : process
    procedure train(attempt : positive) is
      variable began : time;
    begin
      request <= '1';
      wait until sync = '0' for 1 us;
      assert sync = '0' report "CGS did not start" severity failure;
      began := now;
      start_ilas <= '0';
      wait until rising_edge(drp) and busy = '1' for 50 ns;
      assert busy = '1' and valid = '0' report "CGS not acknowledged" severity failure;
      request <= '0';
      if attempt = 3 then
        -- Span a complete 64-clock verification timeout after settling.
        wait for 48 ns;
        wrong_sign <= true;
        wait until sync = '1' for 500 ns;
        assert sync = '0' and busy = '1' and valid = '0'
          report "Released SYNC with persistent lane 2 disparity" severity failure;
        wrong_sign <= false;
      end if;
      wait until sync = '1' for 1 us;
      assert sync = '1' and now - began >= 33 * 4 ns
        report "CGS did not settle and verify" severity failure;
      if attempt = 2 then
        -- Withhold /R/ once. The controller must issue a new request.
        wait until sync = '0' for 5 us;
        assert sync = '0' and busy = '1' and valid = '0'
          report "Missing ILAS retry" severity failure;
        wait until sync = '1' for 1 us;
        assert sync = '1' report "CGS retry did not recover" severity failure;
      end if;
      if attempt = 1 then wait for 128 ns; end if;
      -- Attempts 2 and 3 launch /R/ at the very next K pair boundary.
      start_ilas <= '1';
      wait for 500 ns;
      report "Attempt " & integer'image(attempt) & " ILAS offsets=" & to_hstring(offsets)
             & " ADC A=" & to_hstring(a) & " B=" & to_hstring(b);
      for i in 1 to 64 loop
        wait until falling_edge(core);
        assert busy = '0' and valid = '1' and sync = '1' and lock = '1'
          report "ILAS did not release data" severity failure;
        assert a = x"b5aab5aab5aab5aa" and b = x"554a554a554a554a"
          report "Unexpected ADC samples" severity failure;
      end loop;
    end procedure;
  begin
    wait for 500 ns;
    reset <= '0';
    wait for 18 us;
    assert lock = '1' report "QPLL lock missing" severity failure;
    for attempt in 1 to 3 loop
      train(attempt);
    end loop;
    report "PASS tb_serial_adc real Wizard CGS, timeout, disparity retry and packed samples";
    std.env.finish;
  end process;
end architecture;
