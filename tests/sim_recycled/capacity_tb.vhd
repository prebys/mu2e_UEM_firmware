-- Analyze last. Only the detector and vendor storage are test doubles.
library ieee;
use ieee.std_logic_1164.all;

architecture capacity of peakhigh_fifo is
begin
  -- The final usable 64-bit write must assert FULL in all three FIFOs.
  fifo : entity work.bench_fifo
    generic map (write_words => 2, depth_words => 32766)
    port map (rst, wr_clk, full, din, wr_en, rd_clk, valid, empty, dout, rd_en);
  process
  begin
    wait until rising_edge(rd_clk) and rd_en = '1';
    assert full = '1' report "storage not full on first read" severity failure;
    wait;
  end process;
end architecture;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

architecture capacity of recycled_peak is
begin
  -- Stress both paths concurrently. Number each 32-bit word so a dropped
  -- height, swapped area bank or partial final frame changes the sequence.
  process(clk)
    variable tick, h, a : natural := 0;
  begin
    if rising_edge(clk) then
      height_valid <= '0';
      area_valid <= '0';
      fifo_reset <= '0';
      if inwr = '1' then
        if tick < 6 then fifo_reset <= '1'; end if;
        if tick >= 22 and (tick-22) mod 2 = 0 then
          height_valid <= '1';
          height_word <= std_logic_vector(to_unsigned(h, 32) & to_unsigned(h+1, 32));
          h := h + 2;
        end if;
        if tick >= 28 and (tick-28) mod 3 = 0 then
          area_valid <= '1';
          for i in 0 to 5 loop
            area_frame(191-32*i downto 160-32*i) <= std_logic_vector(to_unsigned(65536+a+i, 32));
          end loop;
          a := a + 6;
        end if;
        tick := tick + 1;
      elsif tick > 0 then
        assert h = 16489*2 and a = 10991*6 report "insufficient overload" severity failure;
        tick := 0;
      end if;
    end if;
  end process;
end architecture;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity capacity_tb is end entity;
architecture test of capacity_tb is
  signal adc, rd, gate, request : std_logic := '0';
  signal reset : std_logic := '1';
  signal valid, done : std_logic;
  signal data : std_logic_vector(31 downto 0);
begin
  adc <= not adc after 2 ns;
  rd <= not rd after 4 ns;
  dut : entity work.peakfinding
    generic map (use_recycled_v2 => true)
    port map (
      rst => reset, readout_reset => reset, clk_a => adc, clk_b => rd, inwr => gate,
      datain1 => (others => '0'), inthr => (others => '0'), ibusy => '0', intrig => '0',
      -- Request beyond capacity so the quotas cannot hide excess output.
      inreq1 => request, inpeakhigh_count => x"000080ff", inpeakarea_count => x"000100ff",
      outwr => valid, outdone => done, dout => data,
      peakvalue => open, sumvalue => open, outevn_number => open, outsumevn_number => open
    );

  process
    procedure expect(word : std_logic_vector(31 downto 0)) is
    begin
      loop
        wait until falling_edge(rd);
        assert done = '0' report "premature done" severity failure;
        exit when valid = '1';
      end loop;
      assert data = word report "expected " & to_hstring(word) & " got " & to_hstring(data) severity failure;
    end procedure;
  begin
    wait for 32 ns;
    reset <= '0';
    gate <= '1';
    wait for 33000 * 4 ns;
    gate <= '0';
    request <= '1', '0' after 8 ns;
    expect(x"aaaaaaaa");
    expect(x"cccccccc");
    for i in 0 to 16383*2-1 loop expect(std_logic_vector(to_unsigned(i, 32))); end loop;
    expect(x"cececece");
    expect(x"dddddddd");
    for i in 0 to 10922*6-1 loop expect(std_logic_vector(to_unsigned(65536+i, 32))); end loop;
    expect(x"dededede");
    expect(x"bbbbbbbb");
    wait until falling_edge(rd);
    assert done = '1' and valid = '0' report "bad completion" severity failure;
    report "PASS capacity 16383 heights 10922 areas";
    std.env.finish;
  end process;

  process
  begin
    wait for 1 ms;
    assert false report "full FIFO blocked readout" severity failure;
  end process;
end architecture;
