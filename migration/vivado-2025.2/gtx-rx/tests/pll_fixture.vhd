library ieee;
use ieee.std_logic_1164.all;
library xil_defaultlib;
use xil_defaultlib.gt_fixture.all;

entity uem_quad_pll is
  port (
    refclk, drpclk, reset : in std_logic;
    locked, ref_lost, pll_clk, pll_refclk : out std_logic
  );
end entity;

architecture model of uem_quad_pll is
begin
  common_ref <= refclk;
  common_drp <= drpclk;
  pll_reset_seen <= reset;
  locked <= xil_defaultlib.gt_fixture.locked;
  ref_lost <= lost;
  pll_clk <= refclk;
  pll_refclk <= refclk;
end architecture;
