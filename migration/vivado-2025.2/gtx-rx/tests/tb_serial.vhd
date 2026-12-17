-- For XSim with the actual generated Wizard and UNISIM/SecureIP models.
library ieee;
use ieee.std_logic_1164.all;

entity tb_serial is
  generic (diagnostics : boolean := false);
end entity;

architecture test of tb_serial is
  type data_t is array (0 to 3) of std_logic_vector(31 downto 0);
  type mask_t is array (0 to 3) of std_logic_vector(3 downto 0);
  type mode_t is (dense, sparse, inverted);
  signal pattern : mode_t := dense;
  signal data : data_t;
  signal isk, disp, nit : mask_t;
  signal drp, refclk, core, reset_sys : std_logic := '0';
  signal reset_gt, align : std_logic := '1';
  signal lock, ready : std_logic;
  signal p, n : std_logic_vector(3 downto 0);
begin
  drp <= not drp after 5 ns;
  refclk <= not refclk after 2 ns;
  core <= transport refclk after 600 ps;
  n <= not p;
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

  serial : process
    -- Eight symbols per block, always start/end at RD- except for the
    -- deliberate parity inversion. One bit every 100 ps in wire order.
    subtype code_t is std_logic_vector(0 to 9);
    constant minus : code_t := "0011111010"; -- K28.5 at negative RD
    constant plus  : code_t := "1100000101";
    constant d21_5 : code_t := "1010101010";
    constant pair : std_logic_vector(0 to 19) := minus & plus;
    constant reverse_pair : std_logic_vector(0 to 19) := plus & minus;
    variable block_bits : std_logic_vector(0 to 79);
  begin
    case pattern is
      when dense    => block_bits := pair & pair & pair & pair;
      when sparse   => block_bits := minus & d21_5 & d21_5 & d21_5 & plus & d21_5 & d21_5 & d21_5;
      when inverted => block_bits := reverse_pair & reverse_pair & reverse_pair & reverse_pair;
    end case;
    for i in block_bits'range loop
      p <= (others => block_bits(i));
      wait for 100 ps;
    end loop;
  end process;

  process (lock, ready)
  begin
    report "QPLL lock " & std_logic'image(lock) & " ready " & std_logic'image(ready);
  end process;

  stimulus : process
    variable seen : std_logic_vector(0 to 3);
    procedure hold(value : std_logic; cycles : positive) is
      variable twice : std_logic_vector(0 to 3) := "0000";
    begin
      wait until rising_edge(core);
      align <= value;
      report "PHASE " & integer'image(now / 1 ps) & " " & mode_t'image(pattern)
             & " align " & std_logic'image(value) & " for " & integer'image(cycles);
      seen := "0000";
      for j in 1 to cycles loop
        wait until falling_edge(core);
        assert ready = '1' and lock = '1' report "lost readiness" severity failure;
        for lane in 0 to 3 loop
          assert nit(lane) = "0000" report "Invalid code in disparity sweep" severity failure;
          -- Allow the previous pattern to drain. In the sparse control
          -- a single comma may occupy any octet until realignment.
          if j > 32 then
            if pattern = sparse then
              assert (isk(lane) = x"1" and data(lane) = x"b5b5b5bc") or
                     (isk(lane) = x"2" and data(lane) = x"b5b5bcb5") or
                     (isk(lane) = x"4" and data(lane) = x"b5bcb5b5") or
                     (isk(lane) = x"8" and data(lane) = x"bcb5b5b5")
                report "Expected one K28.5 and three D21.5 symbols" severity failure;
            else
              assert isk(lane) = x"f" and data(lane) = x"bcbcbcbc"
                report "Expected continuous K28.5" severity failure;
            end if;
          end if;
          if disp(lane) /= "0000" then
            report "Disparity " & mode_t'image(pattern) & " lane " & integer'image(lane)
                   & " mask " & to_hstring(disp(lane));
            assert pattern /= sparse report "Unexpected sparse-stream disparity" severity failure;
            if pattern = inverted then
              assert seen(lane) = '0' and
                     (disp(lane) = "0001" or disp(lane) = "0010" or
                      disp(lane) = "0100" or disp(lane) = "1000")
                report "Expected one wrong-disparity symbol per lane" severity failure;
            else
              -- With short requests both edges can surface in one hold.
              assert disp(lane) = "0001" and j <= 32 and twice(lane) = '0'
                report "Unexpected disparity during the alignment sweep" severity failure;
              twice(lane) := seen(lane);
            end if;
            seen(lane) := '1';
          end if;
        end loop;
      end loop;
      if pattern = inverted then
        assert seen = "1111" report "Missed injected disparity" severity failure;
      end if;
    end procedure;
  begin
    wait for 400 ns;
    for attempt in 1 to 2 loop
      reset_gt <= '1';
      align <= '1';
      wait for 100 ns;
      assert ready = '0' report "GT reset ignored" severity failure;
      reset_gt <= '0';
      wait for 60 ns;
      reset_sys <= '1';
      wait for 10 ns;
      reset_sys <= '0';
      wait until ready = '1' for 60 us;
      assert ready = '1' and lock = '1' report "GT startup timeout" severity failure;
      wait for 500 ns;
      align <= '0';
      -- Observe the pipeline across the last comma realignment. Check
      -- every symbol and K flag, and count disparity indications separately.
      seen := "0000";
      for cycle in 1 to 160 loop
        wait until falling_edge(core);
        assert ready = '1' and lock = '1' report "lost readiness" severity failure;
        for lane in 0 to 3 loop
          assert data(lane) = x"bcbcbcbc" and isk(lane) = "1111" and
                 nit(lane) = "0000"
            report "invalid CGS on lane" & integer'image(lane) & " data=" & to_hstring(data(lane))
                   & " K=" & to_hstring(isk(lane)) & " disp=" & to_hstring(disp(lane))
                   & " NIT=" & to_hstring(nit(lane)) severity failure;
          if disp(lane) /= "0000" then
            report "CGS disparity cycle " & integer'image(cycle) & " lane " & integer'image(lane)
                   & " mask " & to_hstring(disp(lane)) severity warning;
            assert cycle <= 32 and disp(lane) = "0001" and seen(lane) = '0'
              report "Expected at most one byte-0 disparity during CGS release" severity failure;
            seen(lane) := '1';
          end if;
        end loop;
      end loop;
      report "Completed CGS attempt " & integer'image(attempt);
    end loop;
    if diagnostics then
      -- No more resets. Change only the duration of alignment, then the
      -- spacing of the commas. Release on a core edge like jesd204_adc.
      for mode in dense to sparse loop
        pattern <= mode;
        wait until falling_edge(core);
        hold('0', 80);
        for ncycles in 1 to 5 loop
          hold('1', ncycles);
          hold('0', 48);
        end loop;
        hold('1', 128);
        hold('0', 128);
      end loop;
      pattern <= dense;
      hold('0', 80);
      -- Reverse the sign sequence just once, without toggling alignment.
      -- The last plus of one block and first plus of the next now match.
      pattern <= inverted;
      hold('0', 80);
      report "PASS tb_disparity alignment sweep and injected error";
    end if;
    report "PASS tb_serial real Wizard RX startup and K28.5";
    std.env.finish;
  end process;
end architecture;

-- Select this top to run the extra controls without overriding glbl generics.
entity tb_disparity is
end entity;

architecture test of tb_disparity is
begin
  sweep : entity work.tb_serial generic map (diagnostics => true);
end architecture;
