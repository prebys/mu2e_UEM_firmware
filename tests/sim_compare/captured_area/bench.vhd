library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;
use std.env.all;

entity bench is
  generic (vector_path : string := "vectors.txt"; threshold : integer := -500);
end entity;
architecture sim of bench is
  signal clk, rst, gate, hw, aw : std_logic := '0';
  signal height: std_logic_vector(63 downto 0);
  signal area: std_logic_vector(31 downto 0);
  type lanes is array(0 to 3) of std_logic_vector(15 downto 0);
  signal d: lanes := (others => (others => '0'));
begin
  clk <= not clk after 2 ns;
  u: entity work.sumarea_module port map(rst=>rst,clk_a=>clk,inwr=>gate,startplus=>'0',
    datain_org0=>d(0),datain_org1=>d(1),datain_org2=>d(2),datain_org3=>d(3),
    ithr=>std_logic_vector(to_signed(threshold,32)),inbusy=>'0',clk_b=>clk,
    wrdata=>open,outevent_number=>open,sumpeak_out=>open,orst=>open,
    owr_peak_sum=>aw,dout_sum=>area,owr_peak_height=>hw,dout_height=>height);
  process
    file vectors : text open read_mode is vector_path;
    variable l: line;
    variable n: integer;
    variable i: natural := 0;
  begin
    while not endfile(vectors) loop
      readline(vectors,l);
      read(l,n); if n=1 then rst<='1'; else rst<='0'; end if;
      read(l,n); if n=1 then gate<='1'; else gate<='0'; end if;
      for j in 0 to 3 loop read(l,n); d(j)<=std_logic_vector(to_signed(n,16)); end loop;
      wait until rising_edge(clk);
      wait for 100 ps;
      if hw='1' then report "H " & natural'image(i) & " " & to_hstring(height); end if;
      if aw='1' then report "A " & natural'image(i) & " " & to_hstring(area); end if;
      i:=i+1;
      wait until falling_edge(clk);
    end loop;
    finish;
    wait;
  end process;
end architecture;
