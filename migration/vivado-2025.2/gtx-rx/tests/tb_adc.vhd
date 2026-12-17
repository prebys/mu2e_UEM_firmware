-- Exercise the real UEM CGS, ILAS, deskew and sample packing after GT decoding.
library ieee;
use ieee.std_logic_1164.all;
library xil_defaultlib;
use xil_defaultlib.gt_fixture.all;

entity tb_adc is
end entity;

architecture test of tb_adc is
  signal drp_clk, core_clk : std_logic := '0';
  signal reset : std_logic := '1';
  signal reset_core : std_logic;
  signal request, descramble : std_logic := '0';
  signal sync, busy, valid, qpll_lock : std_logic;
  signal lane_sync : std_logic_vector(31 downto 0);
  signal adc_a, adc_b : std_logic_vector(63 downto 0);
  type payload_t is array (0 to 3) of std_logic_vector(31 downto 0);
  constant payload : payload_t := (x"11223344", x"55667788", x"99aabbcc", x"ddeeff00");
  constant packed_a : std_logic_vector(63 downto 0) := x"1155226633774488";
  constant packed_b : std_logic_vector(63 downto 0) := x"99ddaaeebbffcc00";
begin
  drp_clk <= not drp_clk after 5 ns;
  core_clk <= not core_clk after 2 ns;

  reset_sync : entity work.uem_cgs_reset port map (core_clk, reset, reset_core);
  dut : entity work.jesd204_adc
    port map (
      rxn_in => "1111", rxp_in => "0000", reset => reset,
      reset_core => reset_core,
      refclk => core_clk, core_clk => core_clk, qpll_lock => qpll_lock,
      jesd204_sysref => '0', enable_descrambler => descramble,
      adc_data_a => adc_a, adc_data_b => adc_b, adc_dv => valid,
      align_cgs => request, align_busy => busy, sync => sync,
      clk => drp_clk, lane_sync => lane_sync
    );

  watchdog : process
  begin
    wait for 12 us;
    assert false report "JESD ADC test timed out" severity failure;
  end process;

  stimulus : process
    procedure cycles(count : positive) is
    begin
      for i in 1 to count loop
        wait until falling_edge(core_clk);
      end loop;
    end procedure;

    procedure check_cgs(enables : std_logic_vector(3 downto 0)) is
    begin
      assert sync = '0' and busy = '1' and valid = '0'
        report "CGS released SYNC, dropped busy or exposed stale data" severity failure;
      assert comma_p = enables and comma_m = enables
        report "Incorrect comma alignment enables during CGS" severity failure;
    end procedure;

    procedure check_wait_ilas is
    begin
      assert sync = '1' and busy = '1' and valid = '0' and comma_p = x"0" and comma_m = x"0"
        report "Expected SYNC released and all lanes waiting for ILAS" severity failure;
    end procedure;

    -- With no comma, count 256 clocks with alignment enabled. Retry
    -- without another software request or a pulse on the ADC SYNC pin.
    procedure check_find_retry(first_find : time) is
    begin
      while now - first_find < 255 * 4 ns loop
        cycles(1);
        check_cgs(x"f");
      end loop;
      cycles(1);
      check_cgs(x"0");
      cycles(1);
      check_cgs(x"f");
    end procedure;

    procedure settle is
    begin
      -- A full K word freezes alignment even with transient disparity.
      errors(1) <= x"1";
      cycles(1);
      check_cgs(x"0");
      errors(1) <= x"0";
      for tick in 1 to 32 loop
        -- Model the late alignment pulse and a premature /R/. Neither
        -- should start ILAS or change the duration of the settling period.
        if tick = 14 then errors(2) <= x"1"; else errors(2) <= x"0"; end if;
        if tick = 20 then words(0) <= x"1cbcbcbc"; else words(0) <= x"bcbcbcbc"; end if;
        cycles(1);
        check_cgs(x"0");
      end loop;
    end procedure;

    procedure train(skewed : boolean) is
      variable position, offset, index : integer;
      variable octet : std_logic_vector(7 downto 0);
      variable is_k : std_logic;
      variable previous_a : std_logic_vector(63 downto 0);
      variable requested, first_find : time;
    begin
      words <= (others => x"bcbcbcbc");
      flags <= (others => "0000");
      -- The bus holds the request until it observes the busy response.
      wait until rising_edge(drp_clk);
      requested := now;
      request <= '1';
      wait until comma_p = x"f" for 20 ns;
      cycles(1);
      first_find := now;
      assert sync = '0' and comma_p = x"f" and comma_m = x"f"
        report "CGS did not start on all four lanes" severity failure;
      -- Allow three bus clocks for the two synchronizers and sample the
      -- response at the next bus edge, just like the request register.
      wait until rising_edge(drp_clk) and busy = '1' for 40 ns;
      assert now <= requested + 40 ns and busy = '1' and valid = '0'
        report "Late CGS acknowledgement or stale ADC data on retrain" severity failure;
      -- Also exercise a request held past the last ILAS marker.
      if not skewed then request <= '0'; end if;
      cycles(8);
      check_cgs(x"f");

      if not skewed then
        check_find_retry(first_find);
      end if;

      -- A partial K word or an out-of-table character must not freeze alignment.
      flags <= (others => "1111");
      flags(3) <= "0111";
      cycles(8);
      check_cgs(x"f");
      flags(3) <= "1111";
      invalid(2) <= x"4";
      cycles(1);
      check_cgs(x"f");
      invalid(2) <= x"0";
      settle;

      if not skewed then
        -- Each lane is clean most of the time, but never all at once.
        -- Each error source by itself must prevent release.
        for tick in 0 to 63 loop
          errors(0) <= x"0";
          invalid(1) <= x"0";
          flags(2) <= x"f";
          words(3) <= x"bcbcbcbc";
          case tick mod 4 is
            when 0 => errors(0) <= x"1";
            when 1 => invalid(1) <= x"2";
            when 2 => flags(2) <= x"b";
            when others => words(3) <= x"bcbcbc1c";
          end case;
          cycles(1);
          check_cgs(x"0");
        end loop;
        words(3) <= x"bcbcbcbc";
        cycles(1);
        check_cgs(x"f");
        settle;
      else
        -- The first eligible verification edge still sees a bad byte.
        errors(3) <= x"8";
        cycles(1);
        check_cgs(x"0");
        errors(3) <= x"0";
      end if;
      cycles(1);
      check_wait_ilas;

      if skewed then
        -- Keep sending K instead of /R/. The ILAS timeout starts a fresh
        -- handshake even though the original bus request is long gone.
        for tick in 1 to 1023 loop
          cycles(1);
          check_wait_ilas;
        end loop;
        cycles(1);
        check_cgs(x"0");
        cycles(1);
        check_cgs(x"f");
        settle;
        cycles(1);
        check_wait_ilas;

        -- Drop one lane's readiness. Clean-looking stale K words must
        -- not qualify the link while the receiver is down.
        fsm_done(2) <= '0';
        cycles(6);  -- bus source register, two core synchronizers and FSM
        for tick in 1 to 40 loop
          cycles(1);
          check_cgs(x"0");
        end loop;
        fsm_done(2) <= '1';
        wait until comma_p = x"f" for 40 ns;
        cycles(1);
        check_cgs(x"f");
        -- Recovery must also give a late lane the full search interval.
        flags(3) <= x"0";
        check_find_retry(now);
        flags(3) <= x"f";
        settle;
        cycles(1);
        check_wait_ilas;
      end if;

      -- Four 32-octet multiframes. Only the /R/ and /A/ markers matter
      -- to this ILAS implementation. The first received octet is byte 0.
      -- On retraining, delay each successive lane by one word plus one byte.
      for tick in 0 to 80 loop
        for lane in 0 to 3 loop
          if skewed then offset := 5 * lane; else offset := 0; end if;
          for b in 0 to 3 loop
            position := 4 * tick + b - offset;
            is_k := '1';
            if position < 0 then
              octet := x"bc";
            elsif position >= 128 then
              index := position mod 4;
              octet := payload(lane)(8*index+7 downto 8*index);
              -- Alternate 32 user words to expose a one-word lane slip.
              if position < 256 and position mod 8 >= 4 then
                octet := not octet;
              end if;
              is_k := '0';
            elsif position mod 32 = 0 then
              octet := x"1c";
            elsif position mod 32 = 31 then
              octet := x"7c";
            else
              octet := x"00";
              is_k := '0';
            end if;
            words(lane)(8*b+7 downto 8*b) <= octet;
            flags(lane)(b) <= is_k;
          end loop;
        end loop;
        cycles(1);
        assert sync = '1' and comma_p = x"0" and comma_m = x"0"
          report "Unexpected retraining during ILAS or payload" severity failure;
        if tick = 27 then
          assert busy = '1' and valid = '0'
            report "ILAS completed before the fourth /A/" severity failure;
        elsif tick >= 48 and tick < 56 then
          assert (adc_a = packed_a and adc_b = packed_b) or
                 (adc_a = not packed_a and adc_b = not packed_b)
            report "ADC lanes did not deliver the same sample time" severity failure;
          if tick > 48 then
            assert adc_a = not previous_a report "skipped or repeated ADC word" severity failure;
          end if;
          if skewed then
            assert busy = '1' and valid = '0'
              report "Completed a held command before it was cleared" severity failure;
            if tick = 55 then request <= '0'; end if;
          end if;
          previous_a := adc_a;
        end if;
      end loop;

      assert busy = '0' and valid = '1' and sync = '1'
        report "ILAS did not release user data" severity failure;
      -- Each byte contains six bits of word offset and two of byte alignment.
      if skewed then
        assert lane_sync = x"070a0d10" report "wrong lane deskew" severity failure;
      else
        assert lane_sync = x"04040404" report "wrong aligned offsets" severity failure;
      end if;
      assert adc_a = packed_a and adc_b = packed_b
        report "lane or byte order changed in ADC samples" severity failure;
    end procedure;
    -- Scramble a known payload one bit at a time, independently of the
    -- parallel descrambler. Low octet first, MSB first within each octet.
    procedure scrambled_payload is
      type histories is array(0 to 3) of std_logic_vector(14 downto 0);
      variable history : histories := (others => (others => '1'));
      variable encoded : std_logic;
    begin
      descramble <= '1';
      for tick in 1 to 32 loop
        for lane in 0 to 3 loop
          for octet in 0 to 3 loop
            for bit_index in 7 downto 0 loop
              encoded := payload(lane)(8*octet + bit_index) xor history(lane)(13) xor history(lane)(14);
              words(lane)(8*octet + bit_index) <= encoded;
              history(lane) := history(lane)(13 downto 0) & encoded;
            end loop;
          end loop;
        end loop;
        cycles(1);
        if tick >= 16 then
          assert adc_a = packed_a and adc_b = packed_b and valid = '1'
            report "Wrong descrambled ADC payload" severity failure;
        end if;
      end loop;
      descramble <= '0';
    end procedure;
  begin
    locked <= '0';
    fsm_done <= "0000";
    words <= (others => x"00000000");
    flags <= (others => "0000");
    errors <= (others => x"0");
    invalid <= (others => x"0");
    cycles(15);
    reset <= '0';
    cycles(1);
    assert reset_core = '1' report "Early reset release" severity failure;
    cycles(1);
    assert reset_core = '0' report "Late reset release" severity failure;
    cycles(62);
    locked <= '1';
    cycles(10);
    fsm_done <= "1111";
    cycles(32);
    assert qpll_lock = '1' and soft_reset = '0'
      report "ADC reset did not release" severity failure;
    train(false);
    scrambled_payload;
    train(true);
    report "PASS tb_adc CGS settling, retries, ILAS, deskew, descrambling and ADC sample packing";
    std.env.finish;
  end process;
end architecture;
