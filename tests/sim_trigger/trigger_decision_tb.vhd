-- Exercise the actual input synchronizers, qualified edge and gate decision.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity trigger_decision_tb is
  generic (half_period_fs : positive := 2000000);
end entity;

architecture test of trigger_decision_tb is
  constant seed : unsigned(31 downto 0) := x"fffffff8";
  signal clk, fmc0, fmc1, selected, jack, busy : std_logic := '0';
  signal reset : std_logic := '1';
  signal fd : std_logic_vector(3 downto 0) := (others => '0');
  signal mask : std_logic_vector(7 downto 0) := x"7f";
  signal delay, completed : std_logic_vector(31 downto 0) := (others => '0');
  signal accept, done, valid, valid_raw, fifo_rst : std_logic;
  signal alg : std_logic_vector(7 downto 0);
  signal nibble : unsigned(3 downto 0);
  signal recognized, admitted, rejected : unsigned(31 downto 0);
begin
  clk <= not clk after half_period_fs * 1 fs;

  dut : entity work.adc_trigger
    generic map (initial_admitted => seed, initial_rejected => seed)
    port map (
      clk => clk, ext_trig => fmc0, ext_trig_card1 => fmc1, ext_select => jack,
      selected_ext_level => selected, adc_fd => fd, mask => mask, pres => x"0000",
      delay => delay, ibusy => busy, gate_reset => reset, gate_accept => accept,
      trig => done, wrdata => valid, wrdata_raw => valid_raw, outrst => fifo_rst,
      outevn_number => completed, algorithm => alg, trigger_counter_out => nibble,
      recognized_count => recognized, admitted_count => admitted, rejected_count => rejected
    );

  -- Check the actual admission strobe consumed by the waveform bank, even
  -- across carries, configuration transitions, resets and intentional rejects.
  process
    variable r, a, b : unsigned(31 downto 0);
    variable take, blocked, rst : std_logic;
  begin
    wait until rising_edge(clk);
    r := recognized; a := admitted; b := rejected;
    take := accept; blocked := busy; rst := reset;
    wait until falling_edge(clk);
    assert recognized = admitted + rejected and nibble = recognized(3 downto 0)
      report "nonconserving decision or partial carry" severity failure;
    assert recognized = r or recognized = r + 1 severity failure;
    if take = '1' then
      assert rst = '0' and blocked = '0' and admitted = a + 1 and rejected = b
        report "waveform admission diverged from decision" severity failure;
    else
      assert admitted = a and rejected - b = recognized - r
        report "unaccounted recognition" severity failure;
    end if;
    if rst = '1' then
      assert recognized = r and done = '0' and valid = '0' and
             valid_raw = '0' and fifo_rst = '0' report "reset leaked an edge" severity failure;
    end if;
  end process;

  process
    variable expected_a, expected_b : unsigned(31 downto 0) := seed;
    variable written, reset_ticks : natural := 0;

    procedure clocks(n : positive) is
    begin
      for i in 1 to n loop wait until falling_edge(clk); end loop;
    end procedure;

    procedure check(in_a, in_b : natural := 0) is
    begin
      expected_a := expected_a + in_a;
      expected_b := expected_b + in_b;
      assert admitted = expected_a and rejected = expected_b and recognized = expected_a + expected_b
        report "expected accepted/rejected " & to_hstring(expected_a) & "/" & to_hstring(expected_b) &
               ", got " & to_hstring(admitted) & "/" & to_hstring(rejected) severity failure;
    end procedure;

    procedure pulse(signal pin : out std_logic; width : time; offset : time := 1 ps) is
    begin
      wait until rising_edge(clk);
      wait for offset;
      pin <= '1';
      wait for width;
      pin <= '0';
      clocks(8);
    end procedure;
  begin
    -- Holding a jack high across startup or across a source change is not
    -- a new rising edge. The selected diagnostic level must still be high.
    fmc0 <= '1';
    clocks(6);
    reset <= '0';
    clocks(10);
    check;
    assert selected = '1' severity failure;
    fmc0 <= '0';
    clocks(8);

    -- Both pulse widths, both jacks, and 32 launch positions in one nominal
    -- ADC period. Start near 2**32 so all counters and the event number wrap.
    for source in 0 to 1 loop
      if source = 0 then jack <= '0'; else jack <= '1'; end if;
      clocks(8);
      if source = 0 then pulse(fmc1, 500 ns); else pulse(fmc0, 500 ns); end if;
      check;
      for width in 0 to 1 loop
        for phase in 0 to 31 loop
          if phase mod 3 = 1 then busy <= '1'; else busy <= '0'; end if;
          if source = 0 then
            pulse(fmc0, (50 + 450 * width) * 1 ns, phase * 125 ps + 1 ps);
          else
            pulse(fmc1, (50 + 450 * width) * 1 ns, phase * 125 ps + 1 ps);
          end if;
          if busy = '1' then check(0, 1); else check(1, 0); end if;
          assert alg = x"80" and unsigned(completed) = expected_a
            report "zero-delay bypass or external mask failed" severity failure;
        end loop;
      end loop;
    end loop;
    busy <= '0';
    assert recognized = x"00000070" and admitted = x"0000004c" and rejected = x"00000024"
      report "rollover totals differ" severity failure;

    -- Deliberate below-sampling-width cases. A 1 ns pulse strictly between
    -- ADC edges is missed. Likewise, an unsampled low cannot rearm a high.
    pulse(fmc1, 1 ns, 1 ns);
    check;
    fmc1 <= '1';
    clocks(8);
    check(1, 0);
    fmc1 <= '0';
    wait for 1 ns;
    fmc1 <= '1';
    clocks(8);
    check;
    fmc1 <= '0';
    clocks(8);

    -- One sampled low suffices. The bypass is back in Idle on each decision.
    for i in 1 to 64 loop
      fmc1 <= '1'; clocks(1);
      fmc1 <= '0'; clocks(1);
    end loop;
    clocks(8);
    check(64, 0);

    -- The busy level on the decision edge governs admission. Holding high
    -- past release does not queue a rejected edge for a later acquisition.
    fmc1 <= '1'; clocks(3);
    assert accept = '1' severity failure;
    busy <= '1'; clocks(1);
    check(0, 1);
    busy <= '0'; clocks(8);
    check;
    fmc1 <= '0'; clocks(8);
    busy <= '1'; fmc1 <= '1'; clocks(3);
    busy <= '0'; clocks(1);
    check(1, 0);
    fmc1 <= '0'; clocks(8);

    fmc0 <= '1'; clocks(8);
    jack <= '0'; clocks(8);
    check;
    mask <= x"ff"; clocks(8);
    mask <= x"7f"; clocks(8);
    check;
    fmc0 <= '0'; clocks(8);
    pulse(fmc0, 50 ns);
    check(1, 0);

    -- FE selects any fast detect pin. Mixed active sources share a single
    -- edge until all enabled conditions deassert.
    mask <= x"fe"; clocks(8);
    pulse(fmc0, 50 ns);
    check;
    for lane in 0 to 3 loop
      fd(lane) <= '1'; wait for 50 ns;
      fd(lane) <= '0'; clocks(8);
      check(1, 0);
      assert alg = x"01" severity failure;
    end loop;
    mask <= x"7e"; clocks(8);
    fd <= "0011"; fmc0 <= '1'; clocks(8);
    check(1, 0);
    assert alg = x"81" severity failure;
    fmc0 <= '0'; clocks(8);
    fmc0 <= '1'; fd <= "0000"; clocks(8);
    check;
    fmc0 <= '0'; clocks(8);

    -- Reset while the qualified edge is pending, then a one-tick reset
    -- coincident with a physical edge. Neither may manufacture a later edge.
    mask <= x"7f"; clocks(8);
    fmc0 <= '1'; clocks(3);
    assert accept = '1' severity failure;
    reset <= '1'; clocks(1);
    reset <= '0'; clocks(8);
    check;
    fmc0 <= '0'; clocks(8);
    reset <= '1'; fmc0 <= '1'; clocks(1);
    reset <= '0'; clocks(8);
    check;
    fmc0 <= '0'; clocks(8);

    -- Preserve the established timer for the bench setting. Reject another
    -- edge during the open gate and one at the completion decision boundary.
    delay <= x"000061a8";
    fmc0 <= '1'; clocks(4);
    check(1, 0);
    for tick in 0 to 25005 loop
      if valid = '1' then written := written + 1; end if;
      if fifo_rst = '1' then reset_ticks := reset_ticks + 1; end if;
      assert (done = '1') = (tick = 25004)
        report "completion timing changed at tick " & natural'image(tick) severity failure;
      case tick is
        when 10 | 180 => fmc0 <= '0';
        when 50 | 25001 => fmc0 <= '1';
        when others => null;
      end case;
      clocks(1);
    end loop;
    assert written = 25002 and reset_ticks = 2 severity failure;
    check(0, 2);
    fmc0 <= '0'; clocks(8);
    assert unsigned(completed) = expected_a severity failure;

    -- Abort an open gate. Keep previous decisions, but no completion for
    -- the aborted gate, and recover for the next real edge.
    fmc0 <= '1'; clocks(20);
    assert valid = '1' severity failure;
    check(1, 0);
    reset <= '1'; clocks(3);
    reset <= '0'; clocks(10);
    check;
    fmc0 <= '0'; delay <= (others => '0'); clocks(8);
    pulse(fmc0, 50 ns);
    check(1, 0);
    assert unsigned(completed) = expected_a - 1 severity failure;
    report "PASS trigger decisions, half period (fs) " & positive'image(half_period_fs) &
           ", 128 phased pulses, carries, mask, rearm, busy, reset and 25000-tick gate";
    stop;
    wait;
  end process;
end architecture;
