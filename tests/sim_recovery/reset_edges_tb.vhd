-- Both edges of the recovery reset must reach the formatter and the
-- cancellation logic on the same clock. A bus write can land anywhere
-- relative to the ADC and GMII clocks, including during a live request.
library ieee;
use ieee.std_logic_1164.all;
use std.env.all;
library hep337dev;

entity reset_edges_tb is
end entity;

architecture test of reset_edges_tb is
  signal adc, gmii, reset, done, finished : std_logic := '0';
  signal busy, adc_reset, gmii_reset, request : std_logic;
begin
  adc <= not adc after 2 ns;
  gmii <= not gmii after 4 ns;

  handoff : entity hep337dev.uem_gate_handoff
    port map (adc, gmii, reset, done, finished, busy, adc_reset, gmii_reset, request);

  process (adc_reset, gmii_reset)
  begin
    if now > 0 ns then
      if adc_reset'event then
        assert adc = '1' and adc'last_event = 0 ns
          report "ADC reset changed between clock edges" severity failure;
      end if;
      if gmii_reset'event then
        assert gmii = '1' and gmii'last_event = 0 ns
          report "GMII reset changed between clock edges" severity failure;
      end if;
    end if;
  end process;

  process
    procedure send_request is
    begin
      assert busy = '0' and request = '0' report "handoff did not rearm" severity failure;
      wait until falling_edge(adc);
      done <= '1';
      wait until falling_edge(adc);
      done <= '0';
      wait until request = '1' for 24 ns;
      assert busy = '1' and request = '1' report "missing readout request" severity failure;
    end procedure;

    procedure acknowledge is
    begin
      wait until falling_edge(gmii);
      finished <= '1';
      wait until falling_edge(gmii);
      finished <= '0';
      wait for 16 ns;
      assert busy = '0' and request = '0' report "acknowledgement lost" severity failure;
    end procedure;
  begin
    wait for 60 ns;
    for trial in 0 to 159 loop
      send_request;
      if trial >= 80 then
        -- Visit both token polarities before interrupting the next event.
        acknowledge;
        send_request;
      end if;
      wait until rising_edge(gmii);
      wait for (trial mod 80) * 100 ps + 50 ps;
      reset <= '1';
      -- A high and low command need separate transfers on the 100 MHz bus.
      wait for 20 ns;
      assert adc_reset = '1' and gmii_reset = '1' and busy = '1'
        report "missed recovery command" severity failure;
      reset <= '0';
      wait for 25 ns;
      assert adc_reset = '0' and gmii_reset = '0' and request = '0'
        report "reset retained a stale request" severity failure;
      wait for 12 ns;
      send_request;
      acknowledge;
    end loop;
    report "Synchronous reset edges, 80 assertion phases and both token polarities checked";
    finish;
  end process;
end architecture;
