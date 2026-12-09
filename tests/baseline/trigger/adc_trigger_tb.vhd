library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity adc_trigger_baseline_tb is end;
architecture bench of adc_trigger_baseline_tb is
  signal clk, ext, busy : std_logic := '0';
  signal fd : std_logic_vector(3 downto 0) := x"0";
  signal mask : std_logic_vector(7 downto 0) := x"ff";
  signal delay : std_logic_vector(31 downto 0) := (others => '0');
  signal trig, wrdata, raw, rst : std_logic;
  signal event_number : std_logic_vector(31 downto 0);
  signal algorithm : std_logic_vector(7 downto 0);
  signal recognized : unsigned(3 downto 0);

  -- Bits 0..3 count coincidence multiplicity. Bits 4..6 tag specific patterns.
  function algorithms(hits : natural; external_high : boolean) return unsigned is
    variable result : unsigned(7 downto 0) := x"00";
    variable inputs : unsigned(3 downto 0) := to_unsigned(hits, 4);
    variable multiplicity : natural := 0;
  begin
    for i in inputs'range loop
      if inputs(i) = '1' then multiplicity := multiplicity + 1; end if;
    end loop;
    for i in 1 to multiplicity loop result(i-1) := '1'; end loop;
    if hits = 7 then result(4) := '1'; result(6) := '1'; end if;
    if hits = 9 or hits = 11 or hits = 13 then result(5) := '1'; end if;
    if external_high then result(7) := '1'; end if;
    return result;
  end function;
begin
  clk <= not clk after 2 ns;
  dut : entity work.adc_trigger port map (
    clk => clk, adc_fd => fd, ext_trig => ext, mask => mask, pres => x"ffff",
    delay => delay, trig => trig, wrdata => wrdata, wrdata_raw => raw, outrst => rst,
    ibusy => busy, outevn_number => event_number, algorithm => algorithm,
    trigger_counter_out => recognized);

  process
    procedure tick is
    begin
      wait until rising_edge(clk);
      wait for 100 ps;
    end procedure;
    variable expected, latched : unsigned(7 downto 0);
    variable events, requests : natural := 0;
  begin
    tick;
    for hits in 0 to 15 loop
      for e in 0 to 1 loop
        for m in 0 to 255 loop
          fd <= std_logic_vector(to_unsigned(hits, 4));
          if e = 1 then ext <= '1'; else ext <= '0'; end if;
          mask <= std_logic_vector(to_unsigned(m, 8));
          expected := algorithms(hits, e = 1) and not to_unsigned(m, 8);
          tick;
          if expected /= 0 then
            requests := requests + 1;
            latched := expected;
          end if;
          assert recognized = requests mod 16
            report "recognition counter mismatch fd=" & integer'image(hits) &
              " ext=" & integer'image(e) & " mask=" & integer'image(m) severity failure;
          if requests > 0 then
            assert unsigned(algorithm) = latched report "algorithm latch mismatch" severity failure;
          end if;
          assert trig = '0' and unsigned(event_number) = events severity failure;

          -- Keep the input high through the entire readout and one more idle edge.
          tick;
          assert (trig = '1') = (expected /= 0) and (trig = '1' or trig = '0')
            report "zero-delay output timing mismatch" severity failure;
          if expected /= 0 then events := events + 1; end if;
          for i in 1 to 3 loop
            tick;
            assert recognized = requests mod 16 and trig = '0' and unsigned(event_number) = events
              report "duplicate or missing held trigger" severity failure;
          end loop;
          fd <= x"0"; ext <= '0'; tick;
        end loop;
      end loop;
    end loop;

    -- A continuous transition from one nonzero algorithm to another cannot rearm.
    mask <= x"00"; fd <= x"1"; tick;
    requests := requests + 1;
    fd <= x"7"; tick; tick;
    events := events + 1;
    assert recognized = requests mod 16 and algorithm = x"01" and unsigned(event_number) = events
      report "nonzero-to-nonzero transition rearmed" severity failure;
    mask <= x"ff"; tick;
    -- Masking all sources for one sampled edge rearms even if FD stays high.
    mask <= x"00"; tick; tick; tick;
    requests := requests + 1; events := events + 1;
    assert recognized = requests mod 16 and algorithm = x"57" and unsigned(event_number) = events
      report "mask-based rearm failed" severity failure;

    -- Busy suppresses acceptance on the edge after recognition. It does not queue a retry.
    fd <= x"0"; mask <= x"7f"; tick;
    ext <= '1'; tick; busy <= '1'; tick; busy <= '0'; tick; tick;
    requests := requests + 1;
    assert recognized = requests mod 16 and unsigned(event_number) = events and trig = '0'
      report "busy input changed recognition or queued an event" severity failure;
    ext <= '0'; tick;

    -- A high entirely between sample edges can be lost. A short pulse spanning one
    -- edge is sufficient for this synchronous model.
    ext <= '1'; wait for 500 ps; ext <= '0'; tick;
    assert recognized = requests mod 16 report "between-edge pulse recognized" severity failure;
    wait for 3500 ps; ext <= '1'; tick; ext <= '0'; tick;
    requests := requests + 1; events := events + 1;
    assert trig = '1' and recognized = requests mod 16 report "single-sample trigger lost" severity failure;
    tick;
    assert trig = '0' and unsigned(event_number) = events severity failure;

    -- Safe nonzero length above the raw window. Test the reset, both write enables,
    -- final trigger and event count with cycle-exact expectations.
    delay <= x"00000407"; ext <= '1'; tick; ext <= '0';
    for i in 1 to 2 loop
      tick;
      assert rst = '1' and raw = '0' and wrdata = '0' and trig = '0' severity failure;
    end loop;
    tick;
    assert rst = '0' and raw = '0' and wrdata = '0' and trig = '0' severity failure;
    for i in 1 to 1024 loop
      tick;
      assert rst = '0' and raw = '1' and wrdata = '1' and trig = '0'
        report "raw window mismatch at " & integer'image(i) severity failure;
    end loop;
    for i in 1 to 8 loop
      tick;
      assert raw = '0' and wrdata = '1' and trig = '0' report "peak window mismatch" severity failure;
    end loop;
    tick;
    assert trig = '1' and raw = '0' and wrdata = '1' and unsigned(event_number) = events severity failure;
    tick;
    assert trig = '0' and raw = '0' and wrdata = '0' and unsigned(event_number) = events + 1 severity failure;
    -- With delay below 1023 the raw window can decrement the unsigned delay
    -- through zero. Characterize the observable overrun within a bounded run.
    delay <= x"000003fe"; ext <= '1'; tick; ext <= '0';
    for i in 1 to 2048 loop
      tick;
      assert trig = '0' and unsigned(event_number) = events + 1
        report "short-delay baseline behavior changed" severity failure;
    end loop;
    assert raw = '0' and wrdata = '1' report "short-delay write window mismatch" severity failure;
    report "Delay 1022: writes still active, raw low, no event after 2048 clocks";
    report "PASS 8192 FD/external/mask combinations, rearm, busy, sampling, and delayed readout";
    std.env.finish;
    wait;
  end process;
end architecture;
