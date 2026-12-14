-- The upper RX nibble supplies synthetic JESD quartets to ADC3 only.
-- Values match the channel 3 short-area fixture used by sim_timing.
library ieee;
use ieee.std_logic_1164.all;

entity jesd204_adc is
  port (
    rxn_in, rxp_in : in std_logic_vector(3 downto 0);
    reset, refclk, core_clk : in std_logic;
    qpll_lock : out std_logic;
    jesd204_sysref, enable_descrambler : in std_logic;
    adc_data_a, adc_data_b : out std_logic_vector(63 downto 0);
    adc_dv : out std_logic;
    align_cgs : in std_logic;
    align_busy, sync : out std_logic;
    clk : in std_logic;
    lane_sync : out std_logic_vector(31 downto 0)
  );
end entity;

architecture samples of jesd204_adc is
begin
  adc_data_a <= x"0020002000200020";
  with rxp_in select adc_data_b <=
    x"fab0fb60fb700000" when x"1",
    x"f730f900f9000000" when x"2",
    x"f780f9a0f860f7a0" when x"3",
    x"ff60ff50ff40ff70" when x"4",
    x"0020002000200020" when others;
  adc_dv <= '1';
  qpll_lock <= '1';
  align_busy <= '0';
  sync <= '1';
  lane_sync <= (others => '1');
end architecture;
