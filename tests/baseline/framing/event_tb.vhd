library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

entity event_tb is generic (submax : natural := 1); end;
architecture sim of event_tb is
  signal clk, rst, trig, busy, req, ack, raw_req, wr, done, ow, strobe : std_logic := '0';
  signal din, dout : std_logic_vector(31 downto 0);
begin
  clk <= not clk after 4 ns;
  dut : entity work.event_module port map (
    rst => rst, clk => clk, intrig => trig, inevntrig => x"12123434",
    inevn_submax => std_logic_vector(to_unsigned(submax,32)), inbusy => '0', outreq1 => raw_req,
    datain1 => x"feedabcd", inwr1 => '1', done1 => '0',
    outreq2 => req, datain2 => din, done2 => done, inwr2 => wr,
    outbusy1 => open, outbusy2 => open, oack => ack, wren => ow,
    dout => dout, obusy => busy, strobe => strobe,
    event_module_counter1 => open, event_module_counter2 => open, event_module_counter3 => open);

  process
    file words : text open read_mode is "payload.hex";
    variable row : line;
    variable word : std_logic_vector(31 downto 0);
  begin
    rst <= '1';
    wait until falling_edge(clk);
    rst <= '0';
    wait until falling_edge(clk);
    trig <= '1';
    wait until falling_edge(clk);
    trig <= '0';
    assert busy = '1' and ack = '1' report "trigger not accepted" severity failure;
    for subevent in 0 to 1 loop
      wait until req = '1';
      while not endfile(words) loop
        readline(words, row);
        hread(row, word);
        -- The upstream producers can leave gaps between valid words.
        wr <= '0';
        wait until falling_edge(clk);
        din <= word;
        wr <= '1';
        wait until falling_edge(clk);
        exit when word = x"edededed";
      end loop;
      wr <= '0';
      done <= '1';
      wait until falling_edge(clk);
      done <= '0';
      wait until strobe = '1';
      if submax = 0 and subevent = 0 then
        wait until busy = '0';
        wait until falling_edge(clk);
        trig <= '1';
        wait until falling_edge(clk);
        trig <= '0';
      end if;
    end loop;
    wait until falling_edge(clk);
    wait until falling_edge(clk);
    assert busy = '0' and ack = '0' report "event did not return to idle" severity failure;
    std.env.finish;
  end process;

  process(clk)
    file output : text open write_mode is "event.hex";
    variable row : line;
  begin
    if falling_edge(clk) then
      assert raw_req /= '1' report "raw channel unexpectedly requested" severity failure;
      if ow = '1' then
        hwrite(row, dout);
        writeline(output, row);
      end if;
    end if;
  end process;
  process begin wait for 100 us; assert false report "event timeout" severity failure; end process;
end;
