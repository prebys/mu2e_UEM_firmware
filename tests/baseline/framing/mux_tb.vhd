library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity mux_tb is generic (payload_words : positive := 2); end;
architecture sim of mux_tb is
  signal clk, req, done, wr : std_logic := '0';
  signal cr, cw, cd : std_logic_vector(3 downto 0) := "0000";
  signal dout : std_logic_vector(31 downto 0);
  type words is array (0 to 3) of std_logic_vector(31 downto 0);
  signal dbus : words;
begin
  clk <= not clk after 4 ns;
  dut : entity work.peakdata_stream port map (
    rst => '0', clk => clk, inreq => req, inbusy => '0',
    outreq0 => cr(0), outreq1 => cr(1), outreq2 => cr(2), outreq3 => cr(3),
    inwr0 => cw(0), inwr1 => cw(1), inwr2 => cw(2), inwr3 => cw(3),
    indone0 => cd(0), indone1 => cd(1), indone2 => cd(2), indone3 => cd(3),
    datain0 => dbus(0), datain1 => dbus(1), datain2 => dbus(2), datain3 => dbus(3),
    outdone => done, outwr => wr, dout => dout);
  channels: for ch in 0 to 3 generate
    process begin
      wait until cr(ch) = '1';
      for i in 1 to payload_words loop
        cw(ch) <= '1';
        dbus(ch) <= std_logic_vector(to_unsigned(ch*256 + i, 32));
        wait until rising_edge(clk);
      end loop;
      cw(ch) <= '0';
      cd(ch) <= '1';
      wait;
    end process;
  end generate;
  process
    procedure expect(value : std_logic_vector(31 downto 0)) is
    begin
      loop
        wait until falling_edge(clk);
        exit when wr = '1';
      end loop;
      assert dout = value report "mux expected " & to_hstring(value) & " got " & to_hstring(dout) severity failure;
    end;
  begin
    wait until falling_edge(clk); req <= '1';
    wait until falling_edge(clk); req <= '0';
    expect(x"efefefef");
    for ch in 3 downto 0 loop
      expect(x"ee0" & std_logic_vector(to_unsigned(ch,4)) & x"eeee");
      for i in 1 to payload_words loop
        expect(std_logic_vector(to_unsigned(ch*256 + i, 32)));
      end loop;
      expect(x"ecececec");
    end loop;
    expect(x"edededed");
    wait until falling_edge(clk);
    assert done = '1' and wr = '0' report "missing mux completion" severity failure;
    std.env.finish;
  end process;
  process begin wait for 10 us; assert false report "mux timeout" severity failure; end process;
end;
