library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity area_tb is end;
architecture sim of area_tb is
  signal clk, rst, gate, height_wr, area_wr : std_logic := '0';
  signal height : std_logic_vector(63 downto 0);
  signal area : std_logic_vector(31 downto 0);
  type lanes is array(0 to 3) of std_logic_vector(15 downto 0);
  signal samples : lanes := (others => (others => '0'));
begin
  clk <= not clk after 2 ns;
  dut : entity work.sumarea_module port map (
    rst => rst, clk_a => clk, inwr => gate, startplus => '0',
    datain_org0 => samples(0), datain_org1 => samples(1),
    datain_org2 => samples(2), datain_org3 => samples(3),
    ithr => std_logic_vector(to_signed(-8000,32)), inbusy => '0', clk_b => clk,
    wrdata => open, outevent_number => open, sumpeak_out => open, orst => open,
    owr_peak_sum => area_wr, dout_sum => area, owr_peak_height => height_wr, dout_height => height);
  process
    type words is array (0 to 5) of std_logic_vector(31 downto 0);
    constant expected : words := (x"1111cf2c", x"fffbed08", x"fffdaa58",
                                  x"00000020", x"0000001b", x"00000022");
    variable offset, sample : integer;
  begin
    for tick in 0 to 149 loop
      if tick < 8 then rst <= '1'; else rst <= '0'; end if;
      if tick >= 15 and tick < 115 then gate <= '1'; else gate <= '0'; end if;
      for lane in 0 to 3 loop
        -- Full-scale units on the signed 16-bit input. Only the first pulse crosses
        -- threshold while gated. The last pulse is entirely outside the gate.
        offset := 4*tick + lane - 160;
        sample := 0;
        if offset >= 0 and offset < 25 then sample := -10000 - (12 - abs(12 - offset))*500;
        elsif tick >= 80 and tick < 87 then sample := -4000;
        elsif tick >= 128 and tick < 135 then sample := -12000;
        end if;
        samples(lane) <= std_logic_vector(to_signed(sample,16));
      end loop;
      wait until falling_edge(clk);
      if tick = 47 then
        assert height_wr = '1' and height = x"7000001f0000cf2c" report "height word or latency" severity failure;
      elsif tick > 8 then
        assert height_wr = '0' report "extra height" severity failure;
      end if;
      if tick >= 52 and tick <= 57 then
        assert area_wr = '1' and area = expected(tick-52) report "area word or latency" severity failure;
      elsif tick > 8 then
        assert area_wr = '0' report "extra area" severity failure;
      end if;
    end loop;
    std.env.finish;
  end process;
end;
