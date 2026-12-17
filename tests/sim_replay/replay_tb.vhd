library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

entity replay_tb is end;
architecture bench of replay_tb is
  signal clk, ext, accept, valid, fifo_rst, reset, enable, hv, av : std_logic := '0';
  signal select_in : unsigned(5 downto 0) := (others => '0');
  signal live : std_logic_vector(63 downto 0) := x"0040004000400040";
  signal samples, swapped, height : std_logic_vector(63 downto 0);
  signal area : std_logic_vector(191 downto 0);
  signal bclk, wr, locked : std_logic := '0';
  signal addr : std_logic_vector(15 downto 0);
  signal data, status, crc : std_logic_vector(31 downto 0);
  signal ready : std_logic_vector(63 downto 0);
  signal ticks : natural := 126;
begin
  bclk <= not bclk after 5 ns;
  clk <= not clk after 2 ns;
  trigger_unit: entity work.adc_trigger port map(
    clk=>clk, adc_fd=>"0000", ext_trig=>ext, mask=>x"7F", pres=>x"0000",
    delay=>std_logic_vector(to_unsigned(ticks,32)), trig=>open, wrdata=>valid,
    wrdata_raw=>open, outrst=>fifo_rst, ibusy=>'0', outevn_number=>open,
    algorithm=>open, trigger_counter_out=>open, gate_reset=>reset, gate_accept=>accept);
  source: entity work.uem_replay_ram port map(
    bclk, clk, wr, locked, addr, data, status, crc, ready,
    reset, accept, valid, enable & std_logic_vector(select_in), live, samples);

  -- fmc228_interface.vhd:882 and peakfinding.vhd:277-280 on input 4.
  swapped <= samples(31 downto 0) & samples(63 downto 32);
  detector: entity work.recycled_peak port map(
    clk,fifo_rst,'0',valid,swapped(47 downto 32),swapped(63 downto 48),
    swapped(15 downto 0),swapped(31 downto 16),x"FF9C",open,hv,av,height,area);

  process
    file input : text open read_mode is "input.txt";
    file output : text open write_mode is "observed.txt";
    file custom : text open read_mode is "custom.txt";
    variable src, row : line;
    variable expected_crc : std_logic_vector(31 downto 0);
    type block_t is array(0 to 127) of std_logic_vector(63 downto 0);
    variable image : block_t;
    procedure poke(reg : natural; value : std_logic_vector(31 downto 0)) is
    begin
      wait until falling_edge(bclk);
      addr <= std_logic_vector(to_unsigned(reg,16)); data <= value; wr <= '1';
      wait until falling_edge(bclk);
      wait until falling_edge(bclk); -- two-cycle strobe must count once
      wr <= '0';
      wait until falling_edge(bclk);
    end procedure;
    procedure send_image is
    begin
      poke(16#c4#, x"00000002");
      for i in image'range loop
        poke(16#c8#, image(i)(31 downto 0));
        wait until status(1) = '0' for 500 ns;
        poke(16#cc#, image(i)(63 downto 32));
        wait until status(1) = '0' for 500 ns;
      end loop;
      assert crc = expected_crc and status = x"52100021" report "length/CRC" severity failure;
    end procedure;
    variable v, n, elapsed : integer;
  begin
    reset <= '1';
    wait for 20 ns;
    reset <= '0';
    assert ready = x"000000000000000F" severity failure;
    for mode in 0 to 6 loop
      if mode = 6 then
        locked <= '1';
        poke(16#c4#, x"00000002");
        assert status(2) = '1' and ready = x"000000000000000F" severity failure;
        locked <= '0';
        poke(16#c4#, x"00000002");
        poke(16#cc#, x"00000000");
        assert status(2) = '1' and ready = x"0000000000000000" severity failure;
        poke(16#c4#, x"00000002");
        poke(16#c8#, x"00000000");
        poke(16#cc#, x"00000000"); -- still calculating CRC
        assert status(2) = '1' severity failure;
        wait for 500 ns;
        poke(16#c4#, x"00000002");
        poke(16#d0#, x"00000000"); -- short
        assert status(2) = '1' and ready = x"0000000000000000" severity failure;
        poke(16#c4#, x"FFFFFFFF");
        assert ready = x"000000000000000B" severity failure;
        readline(custom,src); hread(src,expected_crc);
        for i in image'range loop
          readline(custom,src); hread(src,image(i));
        end loop;
        send_image;
        poke(16#d0#, not expected_crc);
        assert ready = x"0000000000000000" and status(2) = '1' severity failure;
        send_image;
        poke(16#d0#, expected_crc);
        assert ready = x"000000000000000F" and status(2 downto 0) = "000" severity failure;
      end if;
      -- Modes 0..3 are fixtures, 4 is live bypass, 5 checks exhaustion, 6 is an upload.
      enable <= '0' when mode=4 else '1';
      select_in <= to_unsigned(63,6) when mode=5 else to_unsigned(mode mod 4,6);
      ticks <= 127 when mode=5 else 126;
      wait for 64 ns;
      ext <= '1';
      wait until rising_edge(clk) and accept='1';
      ext <= '0';
      -- An attempted mode change in the gate must have no effect.
      -- The coherent profile holds enable high until readout finishes.
      select_in <= not select_in;
      n:=0;elapsed:=-1;
      for j in 1 to 175 loop
        wait until rising_edge(clk);
        if valid='1' then
          if n=0 then elapsed:=0;end if;
          if mode<4 then
            readline(input,src);
            for lane in 0 to 3 loop
              read(src,v);
              assert to_integer(signed(samples(16*lane+15 downto 16*lane)))=v
                report "sample ordering or prefetch error" severity failure;
            end loop;
          elsif mode=4 then
            assert samples=live report "bypass failed" severity failure;
            live <= std_logic_vector(unsigned(live)+1);
          elsif mode=6 then
            assert samples=image(n) report "uploaded word " & integer'image(n) severity failure;
          elsif n=128 then
            assert samples=x"0000000000000000" report "RAM wrapped" severity failure;
          end if;
          n:=n+1;
        end if;
        wait for 100 ps;
        if mode<5 and (hv='1' or av='1') then
          write(row,integer'image(mode)&" "&integer'image(elapsed)&" ");
          if hv='1' then write(row,to_hstring(height));else write(row,string'("-"));end if;
          write(row,string'(" "));
          if av='1' then write(row,to_hstring(area));else write(row,string'("-"));end if;
          writeline(output,row);
        end if;
        if elapsed>=0 then elapsed:=elapsed+1;end if;
      end loop;
      assert n=ticks+2 report "wrong active gate length" severity failure;

    end loop;
    assert endfile(input) severity failure;
    report "PASS 2048 fixture samples, 128 bypass words, 512 uploaded samples, CRC, boundary and selection checks";
    std.env.finish;
  end process;
end architecture;
