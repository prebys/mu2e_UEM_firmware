library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library xil_defaultlib;
use xil_defaultlib.gt_fixture.all;

entity tb_phy is
end entity;

architecture test of tb_phy is
  signal data : words_t;
  signal isk, disp, nit : masks_t;
  signal drp, refclk, core, reset_sys, reset_gt, align : std_logic := '0';
  signal lock, ready : std_logic;
  signal p, n : std_logic_vector(3 downto 0);
begin
  drp <= not drp after 5 ns;
  refclk <= not refclk after 2 ns;
  core <= transport refclk after 700 ps;
  dut : entity work.jesd204_phy_1
    port map (
      rxp_in => p, rxn_in => n,
      rx_reset_gt => reset_gt, rx_sys_reset => reset_sys, rx_reset_done => ready,
      qpll_refclk => refclk, rx_core_clk => core, drpclk => drp,
      common0_qpll_lock_out => lock, rxencommaalign => align,
      gt_prbssel => "000", tx_sys_reset => '0', tx_reset_gt => '0', tx_core_clk => core,
      gt0_txdata => x"00000000", gt0_txcharisk => "0000",
      gt0_rxdata => data(0), gt0_rxcharisk => isk(0),
      gt0_rxdisperr => disp(0), gt0_rxnotintable => nit(0),
      gt1_txdata => x"00000000", gt1_txcharisk => "0000",
      gt1_rxdata => data(1), gt1_rxcharisk => isk(1),
      gt1_rxdisperr => disp(1), gt1_rxnotintable => nit(1),
      gt2_txdata => x"00000000", gt2_txcharisk => "0000",
      gt2_rxdata => data(2), gt2_rxcharisk => isk(2),
      gt2_rxdisperr => disp(2), gt2_rxnotintable => nit(2),
      gt3_txdata => x"00000000", gt3_txcharisk => "0000",
      gt3_rxdata => data(3), gt3_rxcharisk => isk(3),
      gt3_rxdisperr => disp(3), gt3_rxnotintable => nit(3)
    );

  check_clocks : process
  begin
    wait for 100 ps;
    for i in 1 to 200 loop
      wait for 250 ps;
      assert common_ref = refclk and common_drp = drp and stable_clk = drp and
             drpclk = (drpclk'range => drp) and usrclk = (usrclk'range => core) and usrclk2 = usrclk
        report "Wrong reference, stable, DRP or user clock" severity failure;
    end loop;
    wait;
  end process;

  stimulus : process
    procedure cycles(count : positive) is
    begin
      for i in 1 to count loop
        wait until falling_edge(drp);
      end loop;
    end procedure;
  begin
    words <= (x"01234567", x"89abcdef", x"76543210", x"fedcba98");
    flags <= (x"1", x"2", x"4", x"8");
    errors <= (x"5", x"6", x"3", x"9");
    invalid <= (x"7", x"b", x"d", x"e");
    fsm_done <= "0000";
    lost <= '1';
    request_pll_reset <= '1';
    cycles(1);
    assert soft_reset = '1' and ready = '0' and lock = '0' severity failure;
    assert pll_reset_seen = '1' and raw_lost = '1' severity failure;
    lost <= '0';
    request_pll_reset <= '0';
    cycles(8);
    assert soft_reset = '0' and ready = '0' report "Waiting on lock before startup" severity failure;
    assert pll_reset_seen = '0' and raw_lost = '0' severity failure;
    locked <= '1';
    cycles(1);
    assert raw_lock = '1' and lock = '0' report "Lock CDC bypassed" severity failure;
    cycles(1);
    assert lock = '1' and ready = '0' report "Lock and all-lane ready conflated" severity failure;

    -- During startup the RX FSM pulses QPLLRESET even if lock was high.
    -- Verify this deliberate lock loss does not feed back into SOFT_RESET.
    locked <= '0';
    request_pll_reset <= '1';
    cycles(1);
    request_pll_reset <= '0';
    cycles(4);
    assert lock = '0' and soft_reset = '0' report "QPLL startup reset loop" severity failure;
    locked <= '1';
    fsm_done <= "1111";
    cycles(2);

    for i in 0 to 3 loop
      p <= std_logic_vector(shift_left(to_unsigned(1, 4), i));
      n <= std_logic_vector(shift_left(to_unsigned(1, 4), (i+1) mod 4));
      fsm_done(i) <= '0';
      align <= '1';
      cycles(3);
      assert seen_p = p and seen_n = n and data = words and isk = flags and
             disp = errors and nit = invalid report "Lane mapping" severity failure;
      assert ready = '0' and comma_p = "1111" and comma_m = "1111" severity failure;
      align <= '0';
      cycles(3);
      assert ready = '0' and comma_p = "0000" and comma_m = "0000" severity failure;
      fsm_done <= "1111";
      cycles(1);
      assert ready = '1' report "All lanes should be ready" severity failure;
    end loop;

    reset_gt <= '1';
    cycles(2);
    reset_gt <= '0';
    for i in 1 to 6 loop
      cycles(1);
      assert soft_reset = '1' and ready = '0' report "Gap in GT reset" severity failure;
    end loop;
    reset_sys <= '1';
    cycles(1);
    reset_sys <= '0';
    cycles(7);
    assert soft_reset = '1' and ready = '0' report "Missed system reset pulse" severity failure;
    cycles(1);
    assert soft_reset = '0' and ready = '1' severity failure;
    cycles(2);
    locked <= '0';
    cycles(3);
    assert lock = '0' and ready = '0' and soft_reset = '1' report "Lock loss" severity failure;
    cycles(10);
    assert soft_reset = '0' and ready = '0' report "Restart stuck without lock" severity failure;
    locked <= '1';
    cycles(3);
    assert lock = '1' and ready = '1' report "No recovery" severity failure;
    report "PASS tb_phy clocks, lanes, controls, errors, reset and lock";
    std.env.finish;
  end process;
end architecture;
