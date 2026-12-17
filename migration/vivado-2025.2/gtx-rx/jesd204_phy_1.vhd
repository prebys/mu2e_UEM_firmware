-- RX-only binding for the existing hep337dev.jesd204_adc component.
-- The TX pins are unconnected and all TX inputs are tied off in that design.
library ieee;
use ieee.std_logic_1164.all;
library xil_defaultlib;

entity jesd204_phy_1 is
  port (
    tx_sys_reset, rx_sys_reset, tx_reset_gt, rx_reset_gt : in std_logic;
    tx_reset_done, rx_reset_done : out std_logic;
    qpll_refclk : in std_logic;
    common0_qpll_lock_out, common0_qpll_refclk_out, common0_qpll_clk_out : out std_logic;
    rxencommaalign, tx_core_clk : in std_logic;
    txoutclk : out std_logic;
    rx_core_clk : in std_logic;
    rxoutclk : out std_logic;
    drpclk : in std_logic;
    gt_prbssel : in std_logic_vector(2 downto 0);
    gt0_txdata : in std_logic_vector(31 downto 0);
    gt0_txcharisk : in std_logic_vector(3 downto 0);
    gt1_txdata : in std_logic_vector(31 downto 0);
    gt1_txcharisk : in std_logic_vector(3 downto 0);
    gt2_txdata : in std_logic_vector(31 downto 0);
    gt2_txcharisk : in std_logic_vector(3 downto 0);
    gt3_txdata : in std_logic_vector(31 downto 0);
    gt3_txcharisk : in std_logic_vector(3 downto 0);
    gt0_rxdata : out std_logic_vector(31 downto 0);
    gt0_rxcharisk, gt0_rxdisperr, gt0_rxnotintable : out std_logic_vector(3 downto 0);
    gt1_rxdata : out std_logic_vector(31 downto 0);
    gt1_rxcharisk, gt1_rxdisperr, gt1_rxnotintable : out std_logic_vector(3 downto 0);
    gt2_rxdata : out std_logic_vector(31 downto 0);
    gt2_rxcharisk, gt2_rxdisperr, gt2_rxnotintable : out std_logic_vector(3 downto 0);
    gt3_rxdata : out std_logic_vector(31 downto 0);
    gt3_rxcharisk, gt3_rxdisperr, gt3_rxnotintable : out std_logic_vector(3 downto 0);
    rxn_in, rxp_in : in std_logic_vector(3 downto 0);
    txn_out, txp_out : out std_logic_vector(3 downto 0)
  );
end entity;

architecture native_rx of jesd204_phy_1 is
  signal pll_reset, pll_locked, ref_lost, pll_clk, pll_refclk : std_logic;
  signal fsm_done : std_logic_vector(3 downto 0);
  signal lock_meta, lock_sync, recovery_armed : std_logic := '0';
  signal reset_hold : std_logic_vector(7 downto 0) := (others => '1');
  signal restart, all_ready : std_logic;
  attribute ASYNC_REG : string;
  attribute ASYNC_REG of lock_meta, lock_sync : signal is "TRUE";
begin
  tx_reset_done <= '0';
  txoutclk <= '0';
  txn_out <= (others => '0');
  txp_out <= (others => '0');

  -- The 100 MHz reset pipe in jesd204_adc releases RX_RESET_GT six
  -- clocks before its one-cycle RX_SYS_RESET. Cover both with one request.
  -- The Wizard itself resets the QPLL during initialization. Reacting to
  -- that intentional lock drop can keep the startup FSM in a reset loop.
  -- Arm one recovery attempt only after all four lanes have come up.
  process (drpclk)
  begin
    if rising_edge(drpclk) then
      lock_meta <= pll_locked;
      lock_sync <= lock_meta;
      if rx_reset_gt = '1' or rx_sys_reset = '1' or
         (recovery_armed = '1' and lock_sync = '0') then
        reset_hold <= (others => '1');
        recovery_armed <= '0';
      else
        reset_hold <= reset_hold(6 downto 0) & '0';
        if all_ready = '1' then
          recovery_armed <= '1';
        end if;
      end if;
    end if;
  end process;
  restart <= reset_hold(7);
  -- The CSR reports lock, independently of CGS and lane readiness.
  common0_qpll_lock_out <= lock_sync;
  common0_qpll_clk_out <= pll_clk;
  common0_qpll_refclk_out <= pll_refclk;
  -- Each RX startup FSM already synchronizes its own RXRESETDONE into
  -- SYSCLK (drpclk). Use that completion indication once per lane. A
  -- second sampler of the raw GT output would create reconvergent CDCs.
  rx_reset_done <= all_ready;
  all_ready <= '1' when restart = '0' and lock_sync = '1' and fsm_done = "1111" else '0';

  pll : entity work.uem_quad_pll
    port map (refclk => qpll_refclk, drpclk => drpclk, reset => pll_reset,
              locked => pll_locked, ref_lost => ref_lost,
              pll_clk => pll_clk, pll_refclk => pll_refclk);

  -- Rev 18 ANDs RXUSERRDY_IN with the startup FSM's ready output.
  -- The FSM must run before ILAS can request CGS. Do not wait for payload.
  lanes : entity xil_defaultlib.uem_gtx_rx
    port map (
      sysclk_in => drpclk, soft_reset_rx_in => restart,
      dont_reset_on_data_error_in => '1',
      gt0_qplllock_in => pll_locked, gt0_qpllrefclklost_in => ref_lost,
      gt0_qpllreset_out => pll_reset, gt0_qplloutclk_in => pll_clk,
      gt0_qplloutrefclk_in => pll_refclk, gt0_rxoutclk_out => rxoutclk,

      -- Lane 0
      gt0_gtxrxp_in => rxp_in(0), gt0_gtxrxn_in => rxn_in(0),
      gt0_rxusrclk_in => rx_core_clk, gt0_rxusrclk2_in => rx_core_clk,
      gt0_rxsysclksel_in => "11", gt0_rxlpmen_in => '1',
      gt0_rxpcommaalignen_in => rxencommaalign, gt0_rxmcommaalignen_in => rxencommaalign,
      gt0_rxdata_out => gt0_rxdata, gt0_rxcharisk_out => gt0_rxcharisk,
      gt0_rxdisperr_out => gt0_rxdisperr, gt0_rxnotintable_out => gt0_rxnotintable,
      gt0_rx_fsm_reset_done_out => fsm_done(0),
      gt0_data_valid_in => '1', gt0_rxuserrdy_in => '1', gt0_gtrxreset_in => '0',
      gt0_rxpd_in => "00", gt0_txpd_in => "11", gt0_rxpolarity_in => '0',
      gt0_rxprbssel_in => gt_prbssel, gt0_rxprbscntreset_in => '0',
      gt0_loopback_in => "000", gt0_rxmonitorsel_in => "00",
      gt0_eyescanreset_in => '0', gt0_eyescantrigger_in => '0', gt0_rxcdrhold_in => '0',
      gt0_rxbufreset_in => '0', gt0_rxdfelpmreset_in => '0',
      gt0_rxpcsreset_in => '0', gt0_rxpmareset_in => '0',
      gt0_gttxreset_in => '0', gt0_txpcsreset_in => '0',
      gt0_cpllpd_in => '1', gt0_cpllreset_in => '0', gt0_cplllockdetclk_in => drpclk,
      gt0_gtnorthrefclk0_in => '0', gt0_gtnorthrefclk1_in => '0',
      gt0_gtsouthrefclk0_in => '0', gt0_gtsouthrefclk1_in => '0',
      gt0_gtrefclk0_in => '0', gt0_gtrefclk1_in => '0',
      gt0_drpclk_in => drpclk, gt0_drpaddr_in => (others => '0'),
      gt0_drpdi_in => (others => '0'), gt0_drpen_in => '0', gt0_drpwe_in => '0',

      -- Lane 1
      gt1_gtxrxp_in => rxp_in(1), gt1_gtxrxn_in => rxn_in(1),
      gt1_rxusrclk_in => rx_core_clk, gt1_rxusrclk2_in => rx_core_clk,
      gt1_rxsysclksel_in => "11", gt1_rxlpmen_in => '1',
      gt1_rxpcommaalignen_in => rxencommaalign, gt1_rxmcommaalignen_in => rxencommaalign,
      gt1_rxdata_out => gt1_rxdata, gt1_rxcharisk_out => gt1_rxcharisk,
      gt1_rxdisperr_out => gt1_rxdisperr, gt1_rxnotintable_out => gt1_rxnotintable,
      gt1_rx_fsm_reset_done_out => fsm_done(1),
      gt1_data_valid_in => '1', gt1_rxuserrdy_in => '1', gt1_gtrxreset_in => '0',
      gt1_rxpd_in => "00", gt1_txpd_in => "11", gt1_rxpolarity_in => '0',
      gt1_rxprbssel_in => gt_prbssel, gt1_rxprbscntreset_in => '0',
      gt1_loopback_in => "000", gt1_rxmonitorsel_in => "00",
      gt1_eyescanreset_in => '0', gt1_eyescantrigger_in => '0', gt1_rxcdrhold_in => '0',
      gt1_rxbufreset_in => '0', gt1_rxdfelpmreset_in => '0',
      gt1_rxpcsreset_in => '0', gt1_rxpmareset_in => '0',
      gt1_gttxreset_in => '0', gt1_txpcsreset_in => '0',
      gt1_cpllpd_in => '1', gt1_cpllreset_in => '0', gt1_cplllockdetclk_in => drpclk,
      gt1_gtnorthrefclk0_in => '0', gt1_gtnorthrefclk1_in => '0',
      gt1_gtsouthrefclk0_in => '0', gt1_gtsouthrefclk1_in => '0',
      gt1_gtrefclk0_in => '0', gt1_gtrefclk1_in => '0',
      gt1_drpclk_in => drpclk, gt1_drpaddr_in => (others => '0'),
      gt1_drpdi_in => (others => '0'), gt1_drpen_in => '0', gt1_drpwe_in => '0',

      -- Lane 2
      gt2_gtxrxp_in => rxp_in(2), gt2_gtxrxn_in => rxn_in(2),
      gt2_rxusrclk_in => rx_core_clk, gt2_rxusrclk2_in => rx_core_clk,
      gt2_rxsysclksel_in => "11", gt2_rxlpmen_in => '1',
      gt2_rxpcommaalignen_in => rxencommaalign, gt2_rxmcommaalignen_in => rxencommaalign,
      gt2_rxdata_out => gt2_rxdata, gt2_rxcharisk_out => gt2_rxcharisk,
      gt2_rxdisperr_out => gt2_rxdisperr, gt2_rxnotintable_out => gt2_rxnotintable,
      gt2_rx_fsm_reset_done_out => fsm_done(2),
      gt2_data_valid_in => '1', gt2_rxuserrdy_in => '1', gt2_gtrxreset_in => '0',
      gt2_rxpd_in => "00", gt2_txpd_in => "11", gt2_rxpolarity_in => '0',
      gt2_rxprbssel_in => gt_prbssel, gt2_rxprbscntreset_in => '0',
      gt2_loopback_in => "000", gt2_rxmonitorsel_in => "00",
      gt2_eyescanreset_in => '0', gt2_eyescantrigger_in => '0', gt2_rxcdrhold_in => '0',
      gt2_rxbufreset_in => '0', gt2_rxdfelpmreset_in => '0',
      gt2_rxpcsreset_in => '0', gt2_rxpmareset_in => '0',
      gt2_gttxreset_in => '0', gt2_txpcsreset_in => '0',
      gt2_cpllpd_in => '1', gt2_cpllreset_in => '0', gt2_cplllockdetclk_in => drpclk,
      gt2_gtnorthrefclk0_in => '0', gt2_gtnorthrefclk1_in => '0',
      gt2_gtsouthrefclk0_in => '0', gt2_gtsouthrefclk1_in => '0',
      gt2_gtrefclk0_in => '0', gt2_gtrefclk1_in => '0',
      gt2_drpclk_in => drpclk, gt2_drpaddr_in => (others => '0'),
      gt2_drpdi_in => (others => '0'), gt2_drpen_in => '0', gt2_drpwe_in => '0',

      -- Lane 3
      gt3_gtxrxp_in => rxp_in(3), gt3_gtxrxn_in => rxn_in(3),
      gt3_rxusrclk_in => rx_core_clk, gt3_rxusrclk2_in => rx_core_clk,
      gt3_rxsysclksel_in => "11", gt3_rxlpmen_in => '1',
      gt3_rxpcommaalignen_in => rxencommaalign, gt3_rxmcommaalignen_in => rxencommaalign,
      gt3_rxdata_out => gt3_rxdata, gt3_rxcharisk_out => gt3_rxcharisk,
      gt3_rxdisperr_out => gt3_rxdisperr, gt3_rxnotintable_out => gt3_rxnotintable,
      gt3_rx_fsm_reset_done_out => fsm_done(3),
      gt3_data_valid_in => '1', gt3_rxuserrdy_in => '1', gt3_gtrxreset_in => '0',
      gt3_rxpd_in => "00", gt3_txpd_in => "11", gt3_rxpolarity_in => '0',
      gt3_rxprbssel_in => gt_prbssel, gt3_rxprbscntreset_in => '0',
      gt3_loopback_in => "000", gt3_rxmonitorsel_in => "00",
      gt3_eyescanreset_in => '0', gt3_eyescantrigger_in => '0', gt3_rxcdrhold_in => '0',
      gt3_rxbufreset_in => '0', gt3_rxdfelpmreset_in => '0',
      gt3_rxpcsreset_in => '0', gt3_rxpmareset_in => '0',
      gt3_gttxreset_in => '0', gt3_txpcsreset_in => '0',
      gt3_cpllpd_in => '1', gt3_cpllreset_in => '0', gt3_cplllockdetclk_in => drpclk,
      gt3_gtnorthrefclk0_in => '0', gt3_gtnorthrefclk1_in => '0',
      gt3_gtsouthrefclk0_in => '0', gt3_gtsouthrefclk1_in => '0',
      gt3_gtrefclk0_in => '0', gt3_gtrefclk1_in => '0',
      gt3_drpclk_in => drpclk, gt3_drpaddr_in => (others => '0'),
      gt3_drpdi_in => (others => '0'), gt3_drpen_in => '0', gt3_drpwe_in => '0'
    );
end architecture;
