-- RX pins stand in for ordered 4-sample groups at the JESD output.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
entity jesd204_adc is
    port (
      rxn_in : in std_logic_vector(3 downto 0);
      rxp_in : in std_logic_vector(3 downto 0);
      reset : in std_logic;
      refclk : in std_logic;
      core_clk : in std_logic;
      qpll_lock : out std_logic;
      jesd204_sysref : in std_logic;
      enable_descrambler : in std_logic;
      adc_data_a : out std_logic_vector(63 downto 0);
      adc_data_b : out std_logic_vector(63 downto 0);
      adc_dv : out std_logic;
      align_cgs : in std_logic;
      align_busy : out std_logic;
      sync : out std_logic;
      clk : in std_logic;
      lane_sync : out std_logic_vector(31 downto 0)
    );
end entity;
architecture simulated of jesd204_adc is
  function pedestal(level : natural) return std_logic_vector is
    variable sample : std_logic_vector(15 downto 0) := std_logic_vector(to_unsigned(16*level, 16));
  begin
    return sample & sample & sample & sample;
  end function;
  function triangle(idx : natural) return std_logic_vector is
    variable data : std_logic_vector(63 downto 0);
    variable sample, val : integer;
  begin
    for lane in 0 to 3 loop
      sample := 4 * ((idx mod 8)-1) + lane;
      val := 32;
      if sample >= 0 and sample < 25 then
        val := -10000 - (12 - abs(12 - sample)) * 500;
        if idx > 8 then
          val := val - 1000;
        end if;
      end if;
      data(16*lane+15 downto 16*lane) := std_logic_vector(to_signed(val, 16));
    end loop;
    return data;
  end function;
begin
  -- Nonzero RXN tags the pair of banks before a RAW4 recovery reset.
  adc_data_a <= pedestal(to_integer(unsigned(rxn_in))) when rxn_in /= x"0" else x"0020002000200020";
  adc_data_b <= pedestal(to_integer(unsigned(rxn_in)) + 1) when rxn_in /= x"0" and rxp_in = x"0"
                else triangle(to_integer(unsigned(rxp_in)));
  adc_dv <= '1';
  qpll_lock <= '1';
  align_busy <= '0';
  sync <= '1';
  lane_sync <= (others => '1');
end architecture;
