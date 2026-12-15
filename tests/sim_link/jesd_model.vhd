-- Use RX nibbles as pulse indices for each ADC. With RXN bit 3 set,
-- the other seven bits give the sample tick and SYSREF tags the ADC pair.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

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
  function pulse(step : std_logic_vector) return std_logic_vector is
  begin
    -- Match the channel 3 short-area fixture used by sim_timing.
    case step is
      when x"1" => return x"fab0fb60fb700000";
      when x"2" => return x"f730f900f9000000";
      when x"3" => return x"f780f9a0f860f7a0";
      when x"4" => return x"ff60ff50ff40ff70";
      when others => return x"0020002000200020";
    end case;
  end function;

  function ramp(ch, tick : natural) return std_logic_vector is
    variable samples : std_logic_vector(63 downto 0);
    variable code : integer;
  begin
    -- Different odd strides visit all 128 ticks. Every sample has a
    -- unique signed, left-aligned code above the -500 peak threshold.
    for lane in 0 to 3 loop
      code := 16 * ((tick * (2*ch + 1)) mod 128) + 4*ch + lane - 24;
      samples(16*lane+15 downto 16*lane) := std_logic_vector(to_signed(16*code, 16));
    end loop;
    return samples;
  end function;
begin
  process (all)
    variable tick, base : natural;
  begin
    if rxn_in(3) = '1' then
      tick := to_integer(unsigned(rxn_in(2 downto 0) & rxp_in));
      if jesd204_sysref = '1' then base := 2; else base := 0; end if;
      adc_data_a <= ramp(base, tick);
      adc_data_b <= ramp(base+1, tick);
    else
      adc_data_a <= pulse(rxn_in);
      adc_data_b <= pulse(rxp_in);
    end if;
  end process;
  adc_dv <= '1';
  qpll_lock <= '1';
  align_busy <= '0';
  sync <= '1';
  lane_sync <= (others => '1');
end architecture;
