-- No counter seeding, skipped ADC edges, or simulated FIFO dependencies.
-- Each pulse is the lane-3 permutation of short4_release from short_area.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity long_gate_tb is
  generic (ticks : positive := 300000000);
end entity;

architecture test of long_gate_tb is
  constant period : time := 4 ns;
  constant boundary : natural := 2**28;
  constant marker : natural := 16#1111ff60#;
  signal clk, pin, fifo_rst, valid, done, write_h, write_a : std_logic := '0';
  signal reset : std_logic := '1';
  signal recognized, admitted, rejected : unsigned(31 downto 0);
  signal completed, area : std_logic_vector(31 downto 0);
  signal height : std_logic_vector(63 downto 0);
  type quartet is array (0 to 3) of integer range -32768 to 32767;
  constant pedestal : quartet := (others => 32);
  signal samples : quartet := pedestal;
  signal count_h, count_a : natural := 0;
  signal gate_ok : boolean := false;

  function sample(n : integer) return std_logic_vector is
  begin
    return std_logic_vector(to_signed(n, 16));
  end function;
begin
  clk <= not clk after period/2;

  acquisition : entity work.adc_trigger
    port map (
      clk => clk, ext_trig => pin, adc_fd => "0000", mask => x"7f", pres => x"0000",
      delay => std_logic_vector(to_unsigned(ticks, 32)), ibusy => '0', gate_reset => reset,
      trig => done, wrdata => valid, wrdata_raw => open, outrst => fifo_rst,
      outevn_number => completed, algorithm => open, trigger_counter_out => open,
      recognized_count => recognized, admitted_count => admitted, rejected_count => rejected
    );

  analyzer : entity work.sumarea_module
    port map (
      rst => fifo_rst, clk_a => clk, inwr => valid, startplus => '0',
      datain_org0 => sample(samples(0)), datain_org1 => sample(samples(1)),
      datain_org2 => sample(samples(2)), datain_org3 => sample(samples(3)),
      ithr => x"fffffe0c", inbusy => '0', clk_b => clk, wrdata => open,
      outevent_number => open, sumpeak_out => open, orst => open,
      owr_peak_sum => write_a, dout_sum => area, owr_peak_height => write_h,
      dout_height => height
    );

  process
    variable admitted_at, opened : time;
  begin
    wait until admitted = 1;
    admitted_at := now;
    wait until valid = '1';
    opened := now;
    assert opened - admitted_at = 3 * period severity failure;
    wait until done = '1' or valid = '0';
    assert done = '1' and valid = '1' and now - admitted_at = (ticks + 4) * period
      report "early gate drop or incorrect completion tick" severity failure;
    wait until valid = '0';
    assert now - opened = (ticks + 2) * period severity failure;
    wait until falling_edge(clk);
    assert done = '0' and completed = x"00000001" and
           recognized = 1 and rejected = 0 and admitted = 1 severity failure;
    gate_ok <= true;
    wait;
  end process;

  process (write_h, write_a)
  begin
    if rising_edge(write_h) then count_h <= count_h + 1; end if;
    if rising_edge(write_a) then count_a <= count_a + 1; end if;
  end process;

  process
    variable origin : time;
    variable pulses : natural := 0;
    procedure pulse_at(target : positive) is
      variable stamp : unsigned(31 downto 0) := to_unsigned(target, 32);
      variable word : std_logic_vector(31 downto 0);
    begin
      -- Wire ticks are two greater than the zero-based quartet index.
      wait for origin + (target - 5) * period - now;
      samples <= (0, -1168, -1184, -1360); wait for period;
      samples <= (0, -1792, -1792, -2256); wait for period;
      samples <= (-2144, -1952, -1632, -2176); wait for period;
      samples <= (-144, -192, -176, -160); wait for period;
      samples <= pedestal;
      wait until write_h = '1' for 10 * period;
      assert write_h = '1' and height = x"7" & std_logic_vector(stamp(27 downto 0)) &
             x"000" & std_logic_vector(stamp(31 downto 28)) & x"ff60"
        report "height at tick " & integer'image(target) & " got " & to_hstring(height) severity failure;
      wait until write_a = '1' for 10 * period;
      for i in 0 to 5 loop
        wait until falling_edge(clk);
        case i is
          when 0 => word := x"1111ff60";
          when 1 | 2 => word := x"ffffe120";
          when 4 => word := std_logic_vector(stamp - 1);
          when others => word := std_logic_vector(stamp);
        end case;
        assert write_a = '1' and area = word
          report "area word " & integer'image(i) & " got " & to_hstring(area) severity failure;
      end loop;
      wait until falling_edge(clk);
      pulses := pulses + 1;
      assert write_a = '0' and count_h = pulses and count_a = pulses severity failure;
      report "tick " & integer'image(target) & " height " & to_hstring(height) &
             " begin " & to_hstring(stamp - 1) & " max/end " & to_hstring(stamp);
    end procedure;
  begin
    assert ticks >= 100 severity failure;
    wait for 64 ns;
    reset <= '0';
    wait for 64 ns;
    pin <= '1';
    wait until falling_edge(clk) and valid = '1';
    origin := now;
    wait for 10 * period;
    pin <= '0';
    pulse_at(23);
    if ticks > boundary + 64 then
      pulse_at(boundary - 64);
      pulse_at(boundary);
    end if;
    if ticks > marker + 64 then pulse_at(marker); end if;
    pulse_at(ticks);
    wait for 200 ns;
    assert gate_ok and count_h = pulses and count_a = pulses severity failure;
    report "PASS complete unseeded " & integer'image(ticks) & "-tick gate and signed peak records";
    finish;
    wait;
  end process;

  process
  begin
    wait for (ticks + 200) * period;
    assert false report "gate timed out" severity failure;
  end process;
end architecture;
