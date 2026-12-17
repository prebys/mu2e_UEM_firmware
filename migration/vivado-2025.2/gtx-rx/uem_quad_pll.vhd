-- One common per four-lane receiver. The board already buffers REFCLK0.
library ieee;
use ieee.std_logic_1164.all;
library unisim;
use unisim.vcomponents.all;

entity uem_quad_pll is
  port (
    refclk, drpclk, reset : in std_logic;
    locked, ref_lost, pll_clk, pll_refclk : out std_logic
  );
end entity;

architecture rtl of uem_quad_pll is
begin
  -- 250 MHz * 40 / 1, high band. Parameters checked against the 2025.2
  -- Wizard's common for this operating point. RXOUT_DIV = 1 in the channels.
  quad : GTXE2_COMMON
    generic map (
      SIM_QPLLREFCLK_SEL => "001", SIM_VERSION => "4.0",
      BIAS_CFG => x"0000040000001000", COMMON_CFG => x"00000000",
      QPLL_CFG => x"0680181", QPLL_CLKOUT_CFG => "0000",
      QPLL_COARSE_FREQ_OVRD => "010000", QPLL_COARSE_FREQ_OVRD_EN => '0',
      QPLL_CP => "0000011111", QPLL_CP_MONITOR_EN => '0',
      QPLL_DMONITOR_SEL => '0', QPLL_FBDIV => "0010000000",
      QPLL_FBDIV_MONITOR_EN => '0', QPLL_FBDIV_RATIO => '1',
      QPLL_INIT_CFG => x"000006", QPLL_LOCK_CFG => x"21E8",
      QPLL_LPF => "1111", QPLL_REFCLK_DIV => 1
    )
    port map (
      GTREFCLK0 => refclk, GTREFCLK1 => '0', GTGREFCLK => '0',
      GTNORTHREFCLK0 => '0', GTNORTHREFCLK1 => '0',
      GTSOUTHREFCLK0 => '0', GTSOUTHREFCLK1 => '0',
      QPLLREFCLKSEL => "001", QPLLLOCKDETCLK => drpclk,
      QPLLLOCKEN => '1', QPLLPD => '0', QPLLOUTRESET => '0',
      QPLLRESET => reset, QPLLLOCK => locked, QPLLREFCLKLOST => ref_lost,
      QPLLOUTCLK => pll_clk, QPLLOUTREFCLK => pll_refclk,
      QPLLDMONITOR => open, QPLLFBCLKLOST => open, REFCLKOUTMONITOR => open,
      DRPCLK => drpclk, DRPADDR => (others => '0'), DRPDI => (others => '0'),
      DRPEN => '0', DRPWE => '0', DRPDO => open, DRPRDY => open,
      QPLLRSVD1 => x"0000", QPLLRSVD2 => "11111", PMARSVD => x"00",
      BGBYPASSB => '1', BGMONITORENB => '1', BGPDB => '1',
      BGRCALOVRD => "11111", RCALENB => '1'
    );
end architecture;
