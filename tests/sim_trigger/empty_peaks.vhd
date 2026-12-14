-- Alternative architecture for the bus test. Each request completes once
-- with no peak data. Exercise the actual formatter, handoff and registers.
library ieee;
use ieee.std_logic_1164.all;

architecture empty_peaks of peakdata_stream is
  signal last_req : std_logic := '0';
begin
  outreq0 <= '0'; outreq1 <= '0'; outreq2 <= '0'; outreq3 <= '0';
  outwr <= '0';
  dout <= (others => '0');
  process (clk)
  begin
    if rising_edge(clk) then
      last_req <= inreq;
      outdone <= inreq and not last_req and not rst;
    end if;
  end process;
end architecture;
