-- Verify the entire short-delay interval and the two-stage transition.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity gate_timer_tb is
  generic (first_delay : natural := 0; last_delay : natural := 1025);
end entity;

architecture test of gate_timer_tb is
  signal clk, pin, valid, raw, done, fifo_rst, accept : std_logic := '0';
  signal reset : std_logic := '1';
  signal delay, completed : std_logic_vector(31 downto 0) := (others => '0');
  signal recognized, admitted, rejected : unsigned(31 downto 0);
begin
  clk <= not clk after 2 ns;

  dut : entity work.adc_trigger
    port map (
      clk => clk, ext_trig => pin, adc_fd => "0000", mask => x"7f", pres => x"0000",
      delay => delay, ibusy => '0', gate_reset => reset, gate_accept => accept,
      trig => done, wrdata => valid, wrdata_raw => raw, outrst => fifo_rst,
      outevn_number => completed, algorithm => open, trigger_counter_out => open,
      recognized_count => recognized, admitted_count => admitted, rejected_count => rejected
    );

  process
    variable total : natural := 0;
    procedure exercise(d : natural) is
      variable last, raw_last : natural;
    begin
      if d = 0 then
        last := 0;
        raw_last := 0;
      else
        last := d + 4;
        raw_last := minimum(d, 1023) + 3;
      end if;
      delay <= std_logic_vector(to_unsigned(d, 32));
      pin <= '1';
      wait until falling_edge(clk);
      pin <= '0';
      wait until falling_edge(clk) and accept = '1' for 20 ns;
      assert accept = '1' report "gate did not rearm for delay " & natural'image(d) severity failure;
      total := total + 1;
      -- Tick zero is the edge that samples gate_accept.
      for tick in 0 to last + 1 loop
        wait until falling_edge(clk);
        assert admitted = total and recognized = total and rejected = 0 and accept = '0'
          report "duplicated or missed gate" severity failure;
        assert not is_x(std_logic_vector'(done & fifo_rst & valid & raw)) and
               (done = '1') = (tick = last) and
               (fifo_rst = '1') = (d > 0 and tick < 2) and
               (valid = '1') = (tick >= 3 and tick <= last) and
               (raw = '1') = (tick >= 3 and tick <= raw_last)
          report "bad strobe for delay " & natural'image(d) & " at tick " & natural'image(tick)
          severity failure;
        if tick <= last then
          assert unsigned(completed) = total - 1 severity failure;
        else
          assert unsigned(completed) = total severity failure;
        end if;
      end loop;
    end procedure;
  begin
    assert last_delay >= first_delay severity failure;
    wait for 40 ns;
    reset <= '0';
    wait for 40 ns;
    for d in first_delay to last_delay loop exercise(d); end loop;
    exercise(2047);
    exercise(2048);
    exercise(25000);
    exercise(1);
    exercise(0);
    report "PASS delay " & natural'image(first_delay) & ".." & natural'image(last_delay) &
           ", 2047, 2048, 25000, 1 and 0. Checked reset, valid and completion on each tick.";
    finish;
    wait;
  end process;
end architecture;
