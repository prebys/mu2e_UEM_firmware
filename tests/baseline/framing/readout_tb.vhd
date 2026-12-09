-- One-cycle FIFO read responses isolate the framing state machine from generated Xilinx IP.
-- Each FIFO contains one record, as emitted by area_tb.
library ieee;
use ieee.std_logic_1164.all;
entity peakhigh_fifo is
  port (rst, wr_clk : in std_logic; full : out std_logic; din : in std_logic_vector(63 downto 0);
        wr_en, rd_clk : in std_logic; empty, valid : out std_logic; dout : out std_logic_vector(31 downto 0);
        rd_en : in std_logic);
end;
architecture fixture of peakhigh_fifo is begin
  full <= '0';
  process(rd_clk)
    variable n : natural := 0;
  begin
    if rising_edge(rd_clk) then
      valid <= '0';
      if rd_en = '1' and n < 2 then
        if n=0 then dout <= x"7000001f"; else dout <= x"0000cf2c"; end if;
        valid <= '1'; n := n + 1;
      end if;
      if n=2 then empty <= '1'; else empty <= '0'; end if;
    end if;
  end process;
end;
library ieee;
use ieee.std_logic_1164.all;
entity sumarea_fifo is
  port (rst, wr_clk : in std_logic; full : out std_logic; din : in std_logic_vector(31 downto 0);
        wr_en, rd_clk : in std_logic; valid, empty : out std_logic; dout : out std_logic_vector(31 downto 0);
        rd_en : in std_logic);
end;
architecture fixture of sumarea_fifo is
  type words is array(natural range <>) of std_logic_vector(31 downto 0);
  constant record_words : words := (x"1111cf2c",x"fffbed08",x"fffdaa58",x"00000020",x"0000001b",x"00000022");
begin
  full <= '0';
  process(rd_clk)
    variable n : natural := 0;
  begin
    if rising_edge(rd_clk) then
      valid <= '0';
      if rd_en = '1' and n < record_words'length then
        dout <= record_words(n); valid <= '1'; n := n + 1;
      end if;
      if n=record_words'length then empty <= '1'; else empty <= '0'; end if;
    end if;
  end process;
end;
library ieee;
use ieee.std_logic_1164.all;
entity readout_tb is end;
architecture sim of readout_tb is
  signal clk, req, wr, done : std_logic := '0';
  signal dout : std_logic_vector(31 downto 0);
  type words is array(natural range <>) of std_logic_vector(31 downto 0);
  constant expected : words := (
    x"aaaaaaaa",x"cccccccc",x"7000001f",x"0000cf2c",x"cececece",
    x"dddddddd",x"1111cf2c",x"fffbed08",x"fffdaa58",x"00000020",x"0000001b",x"00000022",
    x"dededede",x"bbbbbbbb");
begin
  clk <= not clk after 4 ns;
  dut : entity work.peakfinding port map (
    rst => '0', clk_a => clk, intrig => '0', inwr => '0', inreq1 => req, ibusy => '0',
    datain1 => (others=>'0'), inthr => x"ffffe0c0", inpeakhigh_count => x"00000001",
    inpeakarea_count => x"00000005", clk_b => clk, outdone => done, outwr => wr,
    peakvalue => open, sumvalue => open, outevn_number => open, outsumevn_number => open, dout => dout);
  process
    variable n : natural := 0;
  begin
    wait until falling_edge(clk); req <= '1';
    wait until falling_edge(clk); req <= '0';
    loop
      wait until falling_edge(clk);
      if wr = '1' then
        assert n < expected'length report "extra peak packet data" severity failure;
        assert dout = expected(n) report "peak packet word " & integer'image(n) & " got " & to_hstring(dout) severity failure;
        n := n + 1;
      end if;
      exit when done = '1';
    end loop;
    assert n = expected'length report "truncated peak packet" severity failure;
    std.env.finish;
  end process;
  process begin wait for 10 us; assert false report "readout timeout" severity failure; end process;
end;
