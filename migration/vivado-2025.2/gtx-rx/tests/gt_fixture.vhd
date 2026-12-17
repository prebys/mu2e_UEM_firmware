-- Decoded-side test double, compiled only by the offline tests.
library ieee;
use ieee.std_logic_1164.all;
package gt_fixture is
  type words_t is array (0 to 3) of std_logic_vector(31 downto 0);
  type masks_t is array (0 to 3) of std_logic_vector(3 downto 0);
  signal words : words_t;
  signal flags, errors, invalid : masks_t;
  signal locked, lost, soft_reset, request_pll_reset, pll_reset_seen : std_logic := '0';
  signal raw_lock, raw_lost, stable_clk, common_ref, common_drp : std_logic;
  signal fsm_done, comma_p, comma_m : std_logic_vector(3 downto 0);
  signal seen_p, seen_n, usrclk, usrclk2, drpclk : std_logic_vector(3 downto 0);
end package;

library ieee;
use ieee.std_logic_1164.all;
use work.gt_fixture.all;

entity uem_gtx_rx is
  port (
    sysclk_in, soft_reset_rx_in, dont_reset_on_data_error_in : in std_logic;
    gt0_qplllock_in, gt0_qpllrefclklost_in, gt0_qplloutclk_in, gt0_qplloutrefclk_in : in std_logic;
    gt0_qpllreset_out, gt0_rxoutclk_out : out std_logic;
    gt0_data_valid_in, gt1_data_valid_in, gt2_data_valid_in, gt3_data_valid_in : in std_logic;
    gt0_cplllockdetclk_in, gt1_cplllockdetclk_in, gt2_cplllockdetclk_in, gt3_cplllockdetclk_in : in std_logic;
    gt0_cpllpd_in, gt1_cpllpd_in, gt2_cpllpd_in, gt3_cpllpd_in : in std_logic;
    gt0_cpllreset_in, gt1_cpllreset_in, gt2_cpllreset_in, gt3_cpllreset_in : in std_logic;
    gt0_gtnorthrefclk0_in, gt1_gtnorthrefclk0_in, gt2_gtnorthrefclk0_in, gt3_gtnorthrefclk0_in : in std_logic;
    gt0_gtnorthrefclk1_in, gt1_gtnorthrefclk1_in, gt2_gtnorthrefclk1_in, gt3_gtnorthrefclk1_in : in std_logic;
    gt0_gtrefclk0_in, gt1_gtrefclk0_in, gt2_gtrefclk0_in, gt3_gtrefclk0_in : in std_logic;
    gt0_gtrefclk1_in, gt1_gtrefclk1_in, gt2_gtrefclk1_in, gt3_gtrefclk1_in : in std_logic;
    gt0_gtsouthrefclk0_in, gt1_gtsouthrefclk0_in, gt2_gtsouthrefclk0_in, gt3_gtsouthrefclk0_in : in std_logic;
    gt0_gtsouthrefclk1_in, gt1_gtsouthrefclk1_in, gt2_gtsouthrefclk1_in, gt3_gtsouthrefclk1_in : in std_logic;
    gt0_drpclk_in, gt1_drpclk_in, gt2_drpclk_in, gt3_drpclk_in : in std_logic;
    gt0_drpen_in, gt1_drpen_in, gt2_drpen_in, gt3_drpen_in : in std_logic;
    gt0_drpwe_in, gt1_drpwe_in, gt2_drpwe_in, gt3_drpwe_in : in std_logic;
    gt0_eyescanreset_in, gt1_eyescanreset_in, gt2_eyescanreset_in, gt3_eyescanreset_in : in std_logic;
    gt0_rxuserrdy_in, gt1_rxuserrdy_in, gt2_rxuserrdy_in, gt3_rxuserrdy_in : in std_logic;
    gt0_eyescantrigger_in, gt1_eyescantrigger_in, gt2_eyescantrigger_in, gt3_eyescantrigger_in : in std_logic;
    gt0_rxcdrhold_in, gt1_rxcdrhold_in, gt2_rxcdrhold_in, gt3_rxcdrhold_in : in std_logic;
    gt0_rxusrclk_in, gt1_rxusrclk_in, gt2_rxusrclk_in, gt3_rxusrclk_in : in std_logic;
    gt0_rxusrclk2_in, gt1_rxusrclk2_in, gt2_rxusrclk2_in, gt3_rxusrclk2_in : in std_logic;
    gt0_rxprbscntreset_in, gt1_rxprbscntreset_in, gt2_rxprbscntreset_in, gt3_rxprbscntreset_in : in std_logic;
    gt0_gtxrxp_in, gt1_gtxrxp_in, gt2_gtxrxp_in, gt3_gtxrxp_in : in std_logic;
    gt0_gtxrxn_in, gt1_gtxrxn_in, gt2_gtxrxn_in, gt3_gtxrxn_in : in std_logic;
    gt0_rxbufreset_in, gt1_rxbufreset_in, gt2_rxbufreset_in, gt3_rxbufreset_in : in std_logic;
    gt0_rxmcommaalignen_in, gt1_rxmcommaalignen_in, gt2_rxmcommaalignen_in, gt3_rxmcommaalignen_in : in std_logic;
    gt0_rxpcommaalignen_in, gt1_rxpcommaalignen_in, gt2_rxpcommaalignen_in, gt3_rxpcommaalignen_in : in std_logic;
    gt0_rxdfelpmreset_in, gt1_rxdfelpmreset_in, gt2_rxdfelpmreset_in, gt3_rxdfelpmreset_in : in std_logic;
    gt0_gtrxreset_in, gt1_gtrxreset_in, gt2_gtrxreset_in, gt3_gtrxreset_in : in std_logic;
    gt0_rxpcsreset_in, gt1_rxpcsreset_in, gt2_rxpcsreset_in, gt3_rxpcsreset_in : in std_logic;
    gt0_rxpmareset_in, gt1_rxpmareset_in, gt2_rxpmareset_in, gt3_rxpmareset_in : in std_logic;
    gt0_rxlpmen_in, gt1_rxlpmen_in, gt2_rxlpmen_in, gt3_rxlpmen_in : in std_logic;
    gt0_rxpolarity_in, gt1_rxpolarity_in, gt2_rxpolarity_in, gt3_rxpolarity_in : in std_logic;
    gt0_gttxreset_in, gt1_gttxreset_in, gt2_gttxreset_in, gt3_gttxreset_in : in std_logic;
    gt0_txpcsreset_in, gt1_txpcsreset_in, gt2_txpcsreset_in, gt3_txpcsreset_in : in std_logic;
    gt0_drpaddr_in, gt1_drpaddr_in, gt2_drpaddr_in, gt3_drpaddr_in : in std_logic_vector(8 downto 0);
    gt0_drpdi_in, gt1_drpdi_in, gt2_drpdi_in, gt3_drpdi_in : in std_logic_vector(15 downto 0);
    gt0_loopback_in, gt1_loopback_in, gt2_loopback_in, gt3_loopback_in : in std_logic_vector(2 downto 0);
    gt0_rxprbssel_in, gt1_rxprbssel_in, gt2_rxprbssel_in, gt3_rxprbssel_in : in std_logic_vector(2 downto 0);
    gt0_rxsysclksel_in, gt1_rxsysclksel_in, gt2_rxsysclksel_in, gt3_rxsysclksel_in : in std_logic_vector(1 downto 0);
    gt0_rxpd_in, gt1_rxpd_in, gt2_rxpd_in, gt3_rxpd_in : in std_logic_vector(1 downto 0);
    gt0_txpd_in, gt1_txpd_in, gt2_txpd_in, gt3_txpd_in : in std_logic_vector(1 downto 0);
    gt0_rxmonitorsel_in, gt1_rxmonitorsel_in, gt2_rxmonitorsel_in, gt3_rxmonitorsel_in : in std_logic_vector(1 downto 0);
    gt0_rx_fsm_reset_done_out, gt1_rx_fsm_reset_done_out, gt2_rx_fsm_reset_done_out, gt3_rx_fsm_reset_done_out : out std_logic;
    gt0_rxdata_out, gt1_rxdata_out, gt2_rxdata_out, gt3_rxdata_out : out std_logic_vector(31 downto 0);
    gt0_rxcharisk_out, gt1_rxcharisk_out, gt2_rxcharisk_out, gt3_rxcharisk_out : out std_logic_vector(3 downto 0);
    gt0_rxdisperr_out, gt1_rxdisperr_out, gt2_rxdisperr_out, gt3_rxdisperr_out : out std_logic_vector(3 downto 0);
    gt0_rxnotintable_out, gt1_rxnotintable_out, gt2_rxnotintable_out, gt3_rxnotintable_out : out std_logic_vector(3 downto 0)
  );
end entity;

architecture model of uem_gtx_rx is
begin
  raw_lock <= gt0_qplllock_in;
  raw_lost <= gt0_qpllrefclklost_in;
  stable_clk <= sysclk_in;
  soft_reset <= soft_reset_rx_in;
  gt0_qpllreset_out <= request_pll_reset;
  gt0_rxoutclk_out <= gt0_rxusrclk_in;
  comma_p <= gt3_rxpcommaalignen_in & gt2_rxpcommaalignen_in & gt1_rxpcommaalignen_in & gt0_rxpcommaalignen_in;
  comma_m <= gt3_rxmcommaalignen_in & gt2_rxmcommaalignen_in & gt1_rxmcommaalignen_in & gt0_rxmcommaalignen_in;
  seen_p <= gt3_gtxrxp_in & gt2_gtxrxp_in & gt1_gtxrxp_in & gt0_gtxrxp_in;
  seen_n <= gt3_gtxrxn_in & gt2_gtxrxn_in & gt1_gtxrxn_in & gt0_gtxrxn_in;
  usrclk <= gt3_rxusrclk_in & gt2_rxusrclk_in & gt1_rxusrclk_in & gt0_rxusrclk_in;
  usrclk2 <= gt3_rxusrclk2_in & gt2_rxusrclk2_in & gt1_rxusrclk2_in & gt0_rxusrclk2_in;
  drpclk <= gt3_drpclk_in & gt2_drpclk_in & gt1_drpclk_in & gt0_drpclk_in;

  gt0_rxdata_out <= words(0);
  gt0_rxcharisk_out <= flags(0);
  gt0_rxdisperr_out <= errors(0);
  gt0_rxnotintable_out <= invalid(0);
  gt0_rx_fsm_reset_done_out <= fsm_done(0);
  assert gt0_rxsysclksel_in = "11" and gt0_rxpd_in = "00" and gt0_txpd_in = "11" and
         gt0_rxlpmen_in = '1' and gt0_cpllpd_in = '1' and gt0_rxpolarity_in = '0' and
         gt0_data_valid_in = '1' and gt0_rxuserrdy_in = '1' and gt0_gtrxreset_in = '0' and
         gt0_drpen_in = '0' and gt0_drpwe_in = '0' and gt0_loopback_in = "000"
    report "Wrong lane 0 control" severity failure;

  gt1_rxdata_out <= words(1);
  gt1_rxcharisk_out <= flags(1);
  gt1_rxdisperr_out <= errors(1);
  gt1_rxnotintable_out <= invalid(1);
  gt1_rx_fsm_reset_done_out <= fsm_done(1);
  assert gt1_rxsysclksel_in = "11" and gt1_rxpd_in = "00" and gt1_txpd_in = "11" and
         gt1_rxlpmen_in = '1' and gt1_cpllpd_in = '1' and gt1_rxpolarity_in = '0' and
         gt1_data_valid_in = '1' and gt1_rxuserrdy_in = '1' and gt1_gtrxreset_in = '0' and
         gt1_drpen_in = '0' and gt1_drpwe_in = '0' and gt1_loopback_in = "000"
    report "Wrong lane 1 control" severity failure;

  gt2_rxdata_out <= words(2);
  gt2_rxcharisk_out <= flags(2);
  gt2_rxdisperr_out <= errors(2);
  gt2_rxnotintable_out <= invalid(2);
  gt2_rx_fsm_reset_done_out <= fsm_done(2);
  assert gt2_rxsysclksel_in = "11" and gt2_rxpd_in = "00" and gt2_txpd_in = "11" and
         gt2_rxlpmen_in = '1' and gt2_cpllpd_in = '1' and gt2_rxpolarity_in = '0' and
         gt2_data_valid_in = '1' and gt2_rxuserrdy_in = '1' and gt2_gtrxreset_in = '0' and
         gt2_drpen_in = '0' and gt2_drpwe_in = '0' and gt2_loopback_in = "000"
    report "Wrong lane 2 control" severity failure;

  gt3_rxdata_out <= words(3);
  gt3_rxcharisk_out <= flags(3);
  gt3_rxdisperr_out <= errors(3);
  gt3_rxnotintable_out <= invalid(3);
  gt3_rx_fsm_reset_done_out <= fsm_done(3);
  assert gt3_rxsysclksel_in = "11" and gt3_rxpd_in = "00" and gt3_txpd_in = "11" and
         gt3_rxlpmen_in = '1' and gt3_cpllpd_in = '1' and gt3_rxpolarity_in = '0' and
         gt3_data_valid_in = '1' and gt3_rxuserrdy_in = '1' and gt3_gtrxreset_in = '0' and
         gt3_drpen_in = '0' and gt3_drpwe_in = '0' and gt3_loopback_in = "000"
    report "Wrong lane 3 control" severity failure;
end architecture;
