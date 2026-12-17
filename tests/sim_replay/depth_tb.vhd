-- Exercise the complete RAM address space with the real profile handshake,
-- trigger and host write trace. The Ethernet test checks the downstream tap.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;
use work.uem_profile.all;

entity depth_tb is
  generic (phase_ps : natural := 0);
end entity;

architecture bench of depth_tb is
  signal bus_clk, adc_clk, gmii, ext, accept, valid, reset, wr, streaming : std_logic := '0';
  signal busy, locked : std_logic := '0';
  signal reg : reg_t := (others => '0');
  signal value, config, status, crc : word_t := (others => '0');
  signal ready, output : std_logic_vector(63 downto 0);
  signal master, active : settings_t;
  constant live : std_logic_vector(63 downto 0) := x"23456789ABCDEF01";
  constant mode_reg : reg_t := x"00C0";
  constant gate_reg : reg_t := x"0044";
  function bits(n : natural) return word_t is
  begin
    return std_logic_vector(to_unsigned(n,32));
  end function;
begin
  bus_clk <= not bus_clk after 5 ns;
  gmii <= not gmii after 4 ns;
  process
  begin
    wait for phase_ps * 1 ps;
    loop
      adc_clk <= not adc_clk;
      wait for 2 ns;
    end loop;
  end process;

  settings : entity work.uem_acquisition_settings
    generic map (experimental_gate_ack => true, use_sample_replay => true)
    port map (bus_clk, adc_clk, gmii, wr, reg, value, reset, accept, busy,
              master, active, open, open, open, config, open, ready, streaming);

  trig : entity work.adc_trigger port map (
    clk => adc_clk, adc_fd => "0000", ext_trig => ext, mask => x"7F",
    pres => x"0000", delay => active.gate_ticks, trig => open, wrdata => valid,
    wrdata_raw => open, outrst => open, ibusy => busy, outevn_number => open,
    algorithm => open, trigger_counter_out => open, gate_reset => reset, gate_accept => accept);

  locked <= config(3) or config(4) or master.replay(6) or streaming;
  ram : entity work.uem_replay_ram port map (
    bus_clk, adc_clk, wr, locked, reg, value, status, crc, ready,
    reset, accept, valid, active.replay, live, output);

  process
    file inputs : text open read_mode is "image.hex";
    file writes : text open read_mode is "writes.hex";
    type memory_t is array(0 to 8191) of std_logic_vector(63 downto 0);
    variable expected : memory_t;
    variable row : line;
    variable address, data : word_t;
    variable complete : std_logic_vector(63 downto 0) := (others => '0');
    variable count : natural := 0;
    procedure poke(a : reg_t; d : word_t) is
    begin
      wait until falling_edge(bus_clk);
      reg <= a; value <= d; wr <= '1';
      wait until falling_edge(bus_clk);
      wr <= '0';
    end procedure;
    procedure setting(a : reg_t; n : natural; expect_failure : boolean := false) is
    begin
      poke(a,bits(n));
      assert config(3) = '1' report "pending missing" severity failure;
      wait until config(3) = '0' for 2 us;
      wait until falling_edge(bus_clk);
      assert config(3) = '0' and (config(5) = '1') = expect_failure
        report "unexpected status " & to_hstring(config) & " for " & to_hstring(a) &
               " value " & integer'image(n) severity failure;
      if expect_failure then
        assert master.replay = "0000000" and active.replay = "0000000" severity failure;
        poke(x"00BC", bits(7));
      elsif a = mode_reg then
        assert unsigned(master.replay) = n and active.replay = master.replay severity failure;
      else
        assert master.gate_ticks = bits(n) and active.gate_ticks = bits(n) severity failure;
      end if;
    end procedure;
    procedure transfer(slot : natural) is
    begin
      -- Consume the Python uploader's BEGIN, 256 write halves and COMMIT.
      for half in 0 to 257 loop
        readline(writes,row);
        hread(row,address); hread(row,data);
        assert address(31 downto 16) = x"CF00" severity failure;
        poke(address(15 downto 0),data);
        if half = 0 then
          assert unsigned(data) = slot and ready = x"0000000000000000" severity failure;
        elsif half <= 256 then
          wait until status(1) = '0' for 400 ns;
          assert status(3 downto 0) = "0001" and unsigned(status(20 downto 12)) = half
            and unsigned(status(9 downto 4)) = slot report "write rejected" severity failure;
        else
          complete(slot) := '1';
          assert crc = data and ready = complete and status(3 downto 0) = "0000"
            report "bad CRC or validity mask" severity failure;
        end if;
      end loop;
    end procedure;
    procedure play(first_slot, ticks : natural; repeats : positive := 1) is
      variable index : natural;
    begin
      setting(gate_reg,ticks);
      setting(mode_reg,64+first_slot);
      streaming <= '1';
      for run in 1 to repeats loop
        wait for 48 ns;
        ext <= '1';
        wait until rising_edge(adc_clk) and accept = '1' for 160 ns;
        assert accept = '1' report "trigger not admitted" severity failure;
        ext <= '0';
        wait until rising_edge(adc_clk) and valid = '1' for 100 ns;
        for q in 0 to ticks+1 loop
          index := 128*first_slot + q;
          assert valid = '1' and output = expected(index)
            report "quartet " & integer'image(index) & " got " & to_hstring(output) &
                   " expected " & to_hstring(expected(index)) severity failure;
          count := count + 1;
          wait until rising_edge(adc_clk);
        end loop;
        assert valid = '0' report "gate overrun" severity failure;
        busy <= '1'; wait for 24 ns;
        busy <= '0'; wait for 56 ns;
      end loop;
      streaming <= '0';
      setting(mode_reg,0);
      assert output = live report "failed live return" severity failure;
    end procedure;
  begin
    for i in expected'range loop
      readline(inputs,row);
      hread(row,expected(i));
    end loop;
    assert endfile(inputs) severity failure;
    reset <= '1'; wait for 40 ns;
    reset <= '0'; wait for 60 ns;
    complete(3 downto 0) := "1111";
    assert ready = complete and output = live severity failure;
    setting(gate_reg,8190);
    setting(mode_reg,64,true); -- slots 4..63 unwritten
    for slot in 0 to 63 loop
      transfer(slot);
    end loop;
    assert endfile(writes) severity failure;

    -- Reject overlong, wrapping and reserved modes even on a full RAM.
    setting(mode_reg,65,true);
    setting(mode_reg,128,true);
    setting(gate_reg,8191);
    setting(mode_reg,64,true);
    setting(gate_reg,127);
    setting(mode_reg,127,true);
    setting(gate_reg,0);
    setting(mode_reg,64,true);

    play(0,8190,2);
    play(1,8062);
    play(31,127);
    play(32,4094);
    play(63,126);
    play(63,1);
    for boundary in 1022 to 1024 loop
      play(7,boundary);
    end loop;

    -- Leave a hole at the low/high validity register boundary.
    poke(x"00C4",bits(32));
    poke(x"00C4",x"FFFFFFFF");
    assert ready = x"FFFFFFFEFFFFFFFF" severity failure;
    setting(gate_reg,8190);
    setting(mode_reg,64,true);
    setting(gate_reg,127);
    setting(mode_reg,95,true);
    play(31,126);
    play(33,3966);
    report "PASS all 8192 addresses, 64 commits, 63 joins, length guards, hole, restart and " &
           integer'image(count) & " comparisons";
    std.env.finish;
  end process;
end architecture;
