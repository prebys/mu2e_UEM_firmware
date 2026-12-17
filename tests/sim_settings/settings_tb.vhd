-- Exercise the public settings interface without the board, IP or any internal
-- signal access. Use independent register images and payload accounting.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;
use work.uem_profile.all;

entity settings_tb is
  generic (
    scenario : string := "race";
    adc_phase_ps : natural := 500;
    adc_half_ps : positive := 2000;
    readout_phase_ps : natural := 500
  );
end entity;

architecture test of settings_tb is
  constant adc_period : time := 2 * adc_half_ps * 1 ps;
  type field_t is (adc0, adc1, csr, mask, prescale, ticks, groups, submax, threshold,
                   heights, areas, card, raw_mode, first_tick);
  type offsets_t is array (field_t) of reg_t;
  type image_t is array (field_t) of word_t;
  constant offset : offsets_t := (
    x"0030", x"0034", x"0038", x"003c", x"0040", x"0044", x"0048",
    x"004c", x"0050", x"0054", x"0058", x"0078", x"009c", x"00a0"
  );
  constant control : reg_t := x"00bc";
  constant empty : image_t := (others => x"00000000");
  constant defaults : image_t := (csr | groups | heights => x"00000001",
                                 areas => x"00000005", others => x"00000000");
  constant gate_fault : natural := 0;
  constant busy_fault : natural := 1;
  constant invalid_fault : natural := 2;
  function bits(n : natural) return word_t is
  begin
    return std_logic_vector(to_unsigned(n, 32));
  end function;

  function widen(data : std_logic_vector) return word_t is
  begin
    return std_logic_vector(resize(unsigned(data), 32));
  end function;

  function image(p : settings_t) return image_t is
  begin
    return (p.adc0_threshold, p.adc1_threshold, p.buffer_csr, widen(p.trigger_mask),
            widen(p.prescale), p.gate_ticks, p.groups, p.submax, p.threshold,
            p.height_limit, p.area_limit, (0 => p.card, others => '0'),
            widen(p.raw_mode), widen(p.first_tick));
  end function;

  function packet_fits(height_last, area_last : natural; raw_groups : natural := 0;
                       channels : positive := 1)
    return boolean is
    -- A single subevent includes both event markers, 40 fixed formatter
    -- words and both quotas on four channels. Either raw mode adds four
    -- framing words. The budget keeps 14 spare words, 10 with raw enabled.
    variable payload : natural := 42 + 4*((height_last + 1) + (area_last + 1));
    variable spare : natural := 14;
  begin
    if raw_groups > 0 then
      payload := payload + 4 + 2*channels*raw_groups;
      spare := 10;
    end if;
    return 4*(payload + spare) <= 8160;
  end function;

  signal adc_running : boolean := true;
  signal bus_clk, adc_clk, readout_clk : std_logic := '0';
  signal write_enable, gate_accept, busy_phase, race_busy : std_logic := '0';
  signal gate_busy, gate_reset, trigger_inhibit : std_logic;
  signal address : reg_t := x"0000";
  signal data : word_t := x"00000000";
  signal bus_settings, adc_settings : settings_t;
  signal height_out, area_out, submax_out, status : word_t;
  signal snapshot : image_t := empty;
  signal admissions, inhibited : natural := 0;
  signal reset_pipe : std_logic_vector(1 downto 0) := "00";
begin
  bus_clk <= not bus_clk after 5 ns;
  process
  begin
    wait for adc_phase_ps * 1 ps;
    loop
      if not adc_running then wait until adc_running; end if;
      adc_clk <= '1'; wait for adc_period/2;
      adc_clk <= '0'; wait for adc_period/2;
    end loop;
  end process;
  process
  begin
    wait for readout_phase_ps * 1 ps;
    loop
      readout_clk <= '1'; wait for 4 ns;
      readout_clk <= '0'; wait for 4 ns;
    end loop;
  end process;

  -- Model the gate handoff's asynchronous assertion and two-edge release.
  process (adc_clk, bus_settings.buffer_csr)
  begin
    if bus_settings.buffer_csr(31) = '1' then
      reset_pipe <= "11";
    elsif rising_edge(adc_clk) then
      reset_pipe <= reset_pipe(0) & '0';
    end if;
  end process;
  gate_reset <= reset_pipe(1);
  gate_busy <= gate_reset or busy_phase or race_busy;

  dut : entity work.uem_acquisition_settings
    generic map (experimental_gate_ack => true)
    port map (
      bus_clk => bus_clk, adc_clk => adc_clk, readout_clk => readout_clk,
      write_enable => write_enable, address => address, data => data,
      gate_reset => gate_reset, gate_accept => gate_accept, gate_busy => gate_busy,
      bus_settings => bus_settings, adc_settings => adc_settings,
      readout_height => height_out, readout_area => area_out, readout_submax => submax_out,
      config_status => status, trigger_inhibit => trigger_inhibit
    );

  -- Take the reference image on the admission edge itself. The settings
  -- must stay frozen through counting and the final formatter handoff.
  process
    variable active, in_readout : boolean := false;
    variable captured : image_t;
    variable handoff : time;
  begin
    wait until rising_edge(adc_clk);
    if trigger_inhibit = '1' then inhibited <= inhibited + 1; end if;
    if gate_reset = '1' then
      active := false;
    elsif gate_accept = '1' then
      assert not active and gate_busy = '0' and trigger_inhibit = '0' severity failure;
      active := true;
      in_readout := false;
      captured := image(adc_settings);
      snapshot <= captured;
      admissions <= admissions + 1;
      if scenario = "race" then
        -- The ADC gate starts on this edge. Zero issues its token one
        -- clock later. One tick passes through the sample and tail states.
        if captured(ticks) = bits(0) then
          handoff := adc_period;
        else
          handoff := 6*adc_period;
        end if;
        race_busy <= '1' after handoff, '0' after handoff + 140 ns;
      end if;
    elsif active and gate_busy = '1' then
      in_readout := true;
    elsif active and in_readout then
      active := false;
    end if;
    wait for 1 ps;
    if active then
      assert image(adc_settings) = captured report "settings changed inside a gate" severity failure;
    end if;
  end process;

  -- The complete GMII tuple must arrive together in two readout clocks,
  -- including simultaneous ADC and readout edges and zero-length gates.
  process
    variable previous, sampled : image_t := empty;
  begin
    wait until rising_edge(readout_clk);
    sampled := snapshot;
    wait for 1 ps;
    assert height_out = previous(heights) and area_out = previous(areas) and
           submax_out = previous(submax) report "mixed or late readout tuple" severity failure;
    previous := sampled;
  end process;

  process
    variable expected : image_t := defaults;
    variable sticky : std_logic_vector(2 downto 0) := "000";
    variable refused : std_logic := '0';

    procedure check is
      variable target : image_t := expected;
    begin
      assert image(bus_settings) = expected report "committed bus profile changed" severity failure;
      target(csr)(31) := '0'; -- Recovery has its own reset path.
      assert image(adc_settings) = target report "ADC/committed profile mismatch" severity failure;
      assert status(31 downto 6) = (31 downto 6 => '0') and status(5) = refused
             and status(3) = '0' and status(2 downto 0) = sticky
        report "status " & to_hstring(status) & " expected reject=" & std_logic'image(refused)
               & " sticky=" & to_hstring(sticky) severity failure;
    end procedure;

    procedure drive(reg : reg_t; value : word_t) is
    begin
      address <= reg;
      data <= value;
      write_enable <= '1';
    end procedure;

    procedure release_bus is
    begin
      write_enable <= '0';
      -- A posted operation must not depend on live bus values.
      address <= x"ffff";
      data <= x"deadbeef";
    end procedure;

    procedure poke(reg : reg_t; value : word_t) is
    begin
      wait until falling_edge(bus_clk);
      drive(reg, value);
      wait until falling_edge(bus_clk);
      release_bus;
    end procedure;

    procedure settle is
    begin
      if status(3) = '1' then
        wait until status(3) = '0' for 500 ns;
      end if;
      wait for 1 ps;
      assert status(3) = '0' report "write stayed pending" severity failure;
    end procedure;

    procedure idle is
    begin
      wait until falling_edge(bus_clk) and status(4 downto 3) = "00" for 1 us;
      assert status(4 downto 3) = "00" and gate_busy = '0' report "did not return idle" severity failure;
    end procedure;

    procedure write_ok(field : field_t; value : word_t) is
    begin
      poke(offset(field), value);
      assert status(3) = '1' and image(bus_settings) = expected
        report "missing pending hold on " & field_t'image(field) severity failure;
      settle;
      expected(field) := value;
      refused := '0';
      check;
    end procedure;

    procedure expect_reject(field : field_t; value : word_t; fault : natural := invalid_fault) is
    begin
      poke(offset(field), value);
      settle;
      sticky(fault) := '1';
      refused := '1';
      check;
    end procedure;

    procedure clear(flags : natural := 7) is
    begin
      poke(control, bits(flags));
      sticky := sticky and not bits(flags)(2 downto 0);
      check;
    end procedure;

    -- The old profile must win a write collision with the actual admission
    -- edge. Earlier completed ADC writes may win before bus acknowledgement.
    procedure race(field : field_t; alternate : natural; delay : time;
                   variable wins, losses : inout natural) is
      variable old, next_image : image_t := expected;
      variable seen : natural := admissions;
      variable value : word_t := defaults(field);
    begin
      if old(field) = value then value := bits(alternate); end if;
      next_image(field) := value;
      assert next_image /= old severity failure;
      wait until falling_edge(bus_clk);
      drive(offset(field), value);
      gate_accept <= '1' after delay, '0' after delay + adc_period;
      wait until falling_edge(bus_clk);
      release_bus;
      if admissions = seen then
        wait until admissions /= seen for 100 ns;
      end if;
      assert admissions = seen + 1 report "missing gate" severity failure;
      settle;
      if snapshot = old then
        sticky(busy_fault) := '1';
        refused := '1';
        losses := losses + 1;
      else
        assert snapshot = next_image report "torn admission" severity failure;
        expected := next_image;
        refused := '0';
        wins := wins + 1;
      end if;
      check;
      wait for 30 ns;
      assert status(4) = '1' report "busy missing during handoff" severity failure;
      wait until race_busy = '0' for 300 ns;
      idle;
      wait for 80 ns;
      check; -- No queued update after busy.
      if snapshot = old then
        write_ok(field, value);
        clear(2);
      end if;
    end procedure;

    procedure exercise_races is
      variable wins, losses : natural;
    begin
      for length in 0 to 1 loop
        write_ok(ticks, bits(length));
        wins := 0;
        losses := 0;
        for i in 0 to 47 loop
          case i mod 3 is
            when 0 => race(submax, 99, i * 1 ns, wins, losses);
            when 1 => race(heights, 99, i * 1 ns, wins, losses);
            when others => race(areas, 299, i * 1 ns, wins, losses);
          end case;
        end loop;
        assert wins > 0 and losses > 0 report "missing collision coverage" severity failure;
        report "ticks=" & integer'image(length) & " applied=" & integer'image(wins)
               & " rejected=" & integer'image(losses);
      end loop;

      -- Now race the gate length itself and toggle RAW1 on a complete
      -- 50/50, 192-group profile. The accepted image sets the token delay.
      write_ok(groups, bits(192));
      write_ok(submax, bits(4));
      write_ok(heights, bits(99));
      write_ok(areas, bits(299));
      wins := 0;
      losses := 0;
      for i in 0 to 47 loop
        race(ticks, 1, i * 1 ns, wins, losses);
        race(raw_mode, 7, (47-i) * 1 ns, wins, losses);
      end loop;
      assert wins > 0 and losses > 0 report "missing gate/RAW1 coverage" severity failure;
      report "gate/RAW1 applied=" & integer'image(wins) & " rejected=" & integer'image(losses);

      write_ok(raw_mode, bits(0));
      write_ok(groups, bits(48));
      wins := 0;
      losses := 0;
      for i in 0 to 47 loop
        race(raw_mode, 16#11#, i * 1 ns, wins, losses);
      end loop;
      assert wins > 0 and losses > 0 report "missing RAW4 arbitration coverage" severity failure;
      report "RAW4 applied=" & integer'image(wins) & " rejected=" & integer'image(losses);
    end procedure;

    procedure exercise_limits is
    begin
      write_ok(adc0, x"deadc0de");
      write_ok(adc1, x"ffffffff");
      write_ok(csr, x"0f000001");
      expect_reject(csr, x"10000001");
      expect_reject(csr, x"00000002");
      write_ok(mask, bits(255));
      expect_reject(mask, bits(256));
      write_ok(prescale, bits(65535));
      expect_reject(prescale, bits(65536));
      write_ok(threshold, x"0000fe0c");
      expect_reject(threshold, x"fffffe0c");
      write_ok(card, bits(1));
      expect_reject(card, bits(2));
      assert inhibited = 6 and trigger_inhibit = '0' report "source settling duration" severity failure;
      write_ok(first_tick, bits(65535));
      expect_reject(first_tick, bits(65536));
      write_ok(ticks, bits(300000000));
      expect_reject(ticks, bits(300000001), gate_fault);
      expect_reject(ticks, x"ffffffff", gate_fault);
      write_ok(ticks, bits(0));
      clear(4);
      clear(1);

      for i in 0 to 128 loop
        if i < 100 then write_ok(submax, bits(i)); else expect_reject(submax, bits(i)); end if;
      end loop;
      expect_reject(submax, x"80000004");

      -- Exercise every encoded count, with a complete-record requirement
      -- and an independent check of the four-channel packet budget.
      for i in 0 to 513 loop
        if i mod 2 = 1 and packet_fits(i, 5) then
          write_ok(heights, bits(i));
        else
          expect_reject(heights, bits(i));
        end if;
      end loop;
      write_ok(heights, bits(1));
      for i in 0 to 517 loop
        if (i+1) mod 6 = 0 and packet_fits(1, i) then
          write_ok(areas, bits(i));
        else
          expect_reject(areas, bits(i));
        end if;
      end loop;
      expect_reject(heights, x"80000001");
      expect_reject(areas, x"80000005");
      write_ok(areas, bits(299));
      write_ok(heights, bits(99));
      write_ok(groups, bits(512));
      expect_reject(groups, bits(0));
      expect_reject(groups, bits(513));
      expect_reject(groups, x"80000001");
      expect_reject(raw_mode, bits(8));
      -- With 50/50 quotas the last permitted RAW1 payload has 192 groups.
      for i in 1 to 512 loop
        write_ok(groups, bits(i));
        if packet_fits(99, 299, i) then
          write_ok(raw_mode, bits(2*(i mod 4) + 1));
          write_ok(raw_mode, bits(0));
        else
          expect_reject(raw_mode, bits(7));
        end if;
      end loop;
      write_ok(groups, bits(192));
      write_ok(raw_mode, bits(7));
      expect_reject(groups, bits(191));
      expect_reject(first_tick, bits(0));
      expect_reject(heights, bits(1));
      expect_reject(areas, bits(5));
      write_ok(raw_mode, bits(0));
      write_ok(first_tick, bits(0));

      -- At 50/50 the limiting factor is payload size (48 groups per
      -- channel). At 25/25 the bank itself limits RAW4 to 128 groups.
      for i in 1 to 128 loop
        write_ok(groups, bits(i));
        if packet_fits(99, 299, i, 4) then
          write_ok(raw_mode, bits(16#11#));
          write_ok(raw_mode, bits(0));
        else
          expect_reject(raw_mode, bits(16#11#));
        end if;
      end loop;
      write_ok(heights, bits(49));
      write_ok(areas, bits(149));
      for i in 0 to 31 loop
        if i <= 7 or i = 16#11# then
          write_ok(raw_mode, bits(i));
        else
          expect_reject(raw_mode, bits(i));
        end if;
      end loop;
      expect_reject(raw_mode, x"80000011");
      expect_reject(raw_mode, x"00000031");
      expect_reject(groups, bits(127));
      expect_reject(first_tick, bits(1));
      expect_reject(heights, bits(1));
      expect_reject(areas, bits(5));
      write_ok(raw_mode, bits(0));
      -- With 128 groups and 25 areas, 45 heights fills the word budget
      -- exactly. A single additional height per channel must not fit.
      write_ok(heights, bits(89));
      write_ok(raw_mode, bits(16#11#));
      write_ok(raw_mode, bits(0));
      write_ok(heights, bits(91));
      expect_reject(raw_mode, bits(16#11#));
      write_ok(heights, bits(49));
      write_ok(groups, bits(129));
      expect_reject(raw_mode, bits(16#11#));
      write_ok(groups, bits(512));
      expect_reject(raw_mode, bits(16#11#));
      write_ok(raw_mode, bits(1));
      expect_reject(raw_mode, bits(16#11#)); -- preserve armed 512-group RAW1
      write_ok(raw_mode, bits(1));
      clear;
      poke(x"007c", x"ffffffff");
      check;
    end procedure;

    procedure exercise_busy is
    begin
      write_ok(groups, bits(192));
      write_ok(heights, bits(99));
      write_ok(areas, bits(299));
      write_ok(submax, bits(4));
      write_ok(raw_mode, bits(7));
      write_ok(ticks, bits(25000));
      wait until falling_edge(adc_clk);
      gate_accept <= '1', '0' after adc_period;
      busy_phase <= '1' after 100 us, '0' after 101 us;
      wait until status(4) = '1' for 80 ns;
      assert status(4) = '1' and gate_busy = '0' report "counting window not protected" severity failure;
      for f in field_t loop
        expect_reject(f, expected(f) xor bits(1), busy_fault);
      end loop;
      clear(2);
      while busy_phase = '0' loop
        wait until falling_edge(bus_clk);
        assert status(4) = '1' report "counting lost busy" severity failure;
      end loop;
      assert status(4) = '1' severity failure;
      wait until falling_edge(bus_clk);
      drive(offset(raw_mode), bits(0));
      wait until falling_edge(bus_clk);
      sticky(busy_fault) := '1';
      refused := '1';
      check;
      -- Keep the rejected write asserted through the return to idle.
      wait until busy_phase = '0';
      idle;
      wait for 100 ns;
      check;
      release_bus;
      wait until rising_edge(bus_clk);
      write_ok(raw_mode, bits(0));
      clear;
    end procedure;

    procedure exercise_held is
    begin
      -- A legitimate long strobe may cross its acknowledgement and a
      -- complete acquisition. It cannot become another write or rejection.
      wait until falling_edge(bus_clk);
      drive(offset(ticks), bits(1));
      wait until falling_edge(bus_clk);
      assert status(3) = '1' severity failure;
      settle;
      expected(ticks) := bits(1);
      check;
      wait until falling_edge(adc_clk);
      gate_accept <= '1', '0' after adc_period;
      busy_phase <= '1' after 6*adc_period, '0' after 200 ns;
      wait until busy_phase = '1';
      wait for 50 ns;
      check;
      wait until busy_phase = '0';
      idle;
      wait for 100 ns;
      check;
      release_bus;
      wait until rising_edge(bus_clk);
      write_ok(ticks, bits(2));
    end procedure;

    procedure exercise_pending is
    begin
      expect_reject(groups, bits(0));
      expect_reject(ticks, bits(300000001), gate_fault);
      poke(offset(threshold), bits(333));
      assert status(3) = '1' severity failure;
      poke(offset(ticks), bits(444));
      assert status(3) = '1' and status(5) = '1' and status(1) = '1' severity failure;
      settle;
      expected(threshold) := bits(333);
      sticky(busy_fault) := '1';
      refused := '1';
      check;
      wait for 100 ns;
      check;
      clear(1);
      clear(2);
      clear(4);
      write_ok(ticks, bits(444));

      -- A write sampled on the previous transaction's final ack edge
      -- still sees pending. Require explicit retry after the first commits.
      poke(offset(groups), bits(61));
      for i in 1 to 4 loop wait until falling_edge(bus_clk); end loop;
      assert status(3) = '1' severity failure;
      poke(offset(areas), bits(35));
      expected(groups) := bits(61);
      sticky(busy_fault) := '1';
      refused := '1';
      check;
      wait for 100 ns;
      check;
      write_ok(areas, bits(35));
      clear;
    end procedure;

    procedure exercise_reset is
    begin
      write_ok(csr, x"05000001");
      write_ok(ticks, bits(1));
      wait until falling_edge(adc_clk);
      gate_accept <= '1', '0' after adc_period;
      busy_phase <= '1' after 6*adc_period;
      wait until status(4) = '1' for 80 ns;
      wait for 40 ns;
      poke(offset(csr), x"8a000000");
      expected(csr) := x"85000001";
      check;
      assert gate_reset = '1' severity failure;
      busy_phase <= '0';
      expect_reject(ticks, bits(0), busy_fault);
      poke(offset(csr), x"09000000");
      expected(csr) := x"05000001";
      refused := '0';
      idle;
      check;
      write_ok(ticks, bits(0));
      clear;
      -- An earlier posted CSR can acknowledge while recovery is held. Its
      -- delayed reply cannot deassert reset or alter the recovery command.
      poke(offset(csr), x"03000001");
      wait until falling_edge(bus_clk);
      poke(offset(csr), x"80000000");
      settle;
      wait for 80 ns;
      assert gate_reset = '1' and bus_settings.buffer_csr = x"83000001"
        report "posted CSR undid recovery" severity failure;
      poke(offset(csr), x"00000000");
      expected(csr) := x"03000001";
      idle;
      check;
    end procedure;

    procedure exercise_w1c is
    begin
      exercise_pending;
      expect_reject(groups, bits(0));
      expect_reject(ticks, x"ffffffff", gate_fault);
      poke(offset(first_tick), bits(111));
      poke(offset(ticks), bits(555));
      settle;
      expected(first_tick) := bits(111);
      sticky(busy_fault) := '1';
      check;
      poke(offset(first_tick), bits(222));
      poke(control, bits(7));
      assert status(3) = '1' severity failure;
      assert status(2 downto 0) = "000"
        report "W1C ignored while pending, status " & to_hstring(status) severity failure;
      settle;
      expected(first_tick) := bits(222);
      sticky := "000";
      refused := '0';
      check;
    end procedure;
    procedure exercise_old_reply is
    begin
      -- A later recovery command is the last settings write. A delayed
      -- rejection of the older command must still set the sticky error.
      poke(offset(ticks), bits(123));
      poke(offset(csr), x"80000001");
      assert gate_reset = '1' and status(5) = '0' and status(3) = '1'
        report "recovery command was not accepted immediately" severity failure;
      settle;
      assert gate_reset = '1' and status(1) = '1' and image(bus_settings)(ticks) = bits(0)
        report "pending tick write was not rejected by reset" severity failure;
      assert status(5) = '0'
        report "earlier rejection replaced last successful reset status " & to_hstring(status) severity failure;
      poke(offset(csr), bits(1));
      idle;
      sticky(busy_fault) := '1';
      check;
      clear;
    end procedure;

    procedure exercise_set_dominance is
    begin
      -- Schedule W1C on the bus edge which consumes a rejected ADC ack.
      -- The old error clears, the new error must still be visible.
      wait until falling_edge(bus_clk);
      drive(offset(ticks), bits(55));
      gate_accept <= '1' after 14 ns, '0' after 14 ns + adc_period;
      busy_phase <= '1' after 14 ns + adc_period, '0' after 180 ns;
      wait until falling_edge(bus_clk);
      release_bus;
      for i in 1 to 4 loop wait until falling_edge(bus_clk); end loop;
      assert status(3) = '1' and status(1) = '0' severity failure;
      poke(control, bits(2));
      sticky(busy_fault) := '1';
      refused := '1';
      check;
      wait until busy_phase = '0';
      idle;
      check;
      clear;
    end procedure;

    procedure exercise_stall is
    begin
      -- The bus remains available if the ADC clock stops. Only the posted
      -- command may complete on restart. There is no implicit second write.
      wait until falling_edge(adc_clk);
      adc_running <= false;
      poke(offset(ticks), bits(444));
      wait for 1 us;
      assert status = x"00000008" and image(bus_settings) = expected severity failure;
      poke(offset(threshold), bits(55));
      assert status = x"0000002a" and image(bus_settings) = expected severity failure;
      wait for 100 ns;
      adc_running <= true;
      settle;
      expected(ticks) := bits(444);
      sticky(busy_fault) := '1';
      refused := '1';
      check;
      wait for 80 ns;
      check;
      write_ok(threshold, bits(55));
      clear;
    end procedure;

  begin
    wait for 100 ns;
    check;
    if scenario = "race" then
      exercise_races;
    elsif scenario = "limits" then
      exercise_limits;
    elsif scenario = "busy" then
      exercise_busy;
    elsif scenario = "held" then
      exercise_held;
    elsif scenario = "pending" then
      exercise_pending;
    elsif scenario = "reset" then
      exercise_reset;
    elsif scenario = "w1c" then
      exercise_w1c;
    elsif scenario = "latest" then
      exercise_old_reply;
      -- The superseded reply must not mask a subsequent rejection.
      exercise_set_dominance;
    elsif scenario = "dominance" then
      exercise_set_dominance;
    elsif scenario = "stall" then
      exercise_stall;
    else
      assert false report "unknown scenario" severity failure;
    end if;
    report "PASS " & scenario & " ADC phase=" & integer'image(adc_phase_ps)
           & " GMII phase=" & integer'image(readout_phase_ps) & " gates=" & integer'image(admissions);
    stop;
    wait;
  end process;

  process
  begin
    wait for 2 ms;
    assert false report "settings test timed out" severity failure;
    wait;
  end process;
end architecture;
