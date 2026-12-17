library ieee;
use ieee.std_logic_1164.all;

entity sumarea_module is
  port (
    rst, clk_a, inwr, startplus : in std_logic;
    datain_org0, datain_org1, datain_org2, datain_org3 : in std_logic_vector(15 downto 0);
    ithr : in std_logic_vector(31 downto 0);
    inbusy, clk_b : in std_logic;
    wrdata : out std_logic;
    outevent_number, sumpeak_out : out std_logic_vector(31 downto 0);
    orst, owr_peak_sum : out std_logic;
    dout_sum : out std_logic_vector(31 downto 0);
    owr_peak_height : out std_logic;
    dout_height : out std_logic_vector(63 downto 0);
    clear_fifo : in std_logic := '0'
  );
end entity;

architecture stimulus of sumarea_module is
begin
  -- Inject already-formed records. The peakfinding unit still owns both FIFO read ports.
  -- The stimulus does not have the analyzer's first-write detector.
  -- peakfinding also includes clear_fifo in this producer reset.
  orst <= rst;
  dout_height <= datain_org1 & datain_org0 & datain_org3 & datain_org2;
  dout_sum <= datain_org1 & datain_org0;
  owr_peak_height <= inwr when datain_org1(15 downto 12) = x"1" else '0';
  owr_peak_sum <= inwr when datain_org1(15 downto 12) = x"2" else '0';
  wrdata <= '0';
  outevent_number <= (others => '0');
  sumpeak_out <= (others => '0');
end architecture;
