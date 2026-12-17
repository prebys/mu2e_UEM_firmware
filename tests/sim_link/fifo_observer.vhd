-- Optional simulation-only architecture. Keep the original queue and
-- observe the actual pins, including both serialized area banks.
library ieee;
use ieee.std_logic_1164.all;

architecture observed of peakhigh_fifo is
begin
  queue : entity work.peakhigh_fifo(model)
    port map (rst, wr_clk, full, din, wr_en, rd_clk, empty, valid, dout, rd_en);

  process(rst, wr_clk, rd_clk, wr_en, rd_en)
    variable nw, nr : natural := 0;
    variable wrote, read_out : boolean := false;
    variable last_wr, last_rd, read_start : time := 0 ns;
    procedure log(event : string) is
    begin
      report "FIFO_PIN " & rst'path_name & " " & integer'image(now / 1 ps) & " " & event;
    end procedure;
  begin
    if rst'event and rst = '1' then
      nw := 0;
      nr := 0;
      wrote := false;
      read_out := false;
      log("assert");
    elsif falling_edge(rst) then
      log("release " & natural'image(nw) & " " & natural'image(nr));
    end if;
    -- Measure first enable assertion, even before it is clocked. The
    -- reset interval and post-release window are checked in Python.
    if wr_en = '1' and not wrote then
      log("write");
      wrote := true;
    end if;
    -- A delta-only pulse at the end of an area quota can look like an
    -- early first read of the next bank. Fail the trace if that happens.
    if rising_edge(rd_en) then
      read_start := now;
    elsif falling_edge(rd_en) and rst = '0' then
      assert now > read_start report "zero-duration FIFO read enable" severity failure;
    end if;
    if rd_en = '1' and not read_out then
      log("read");
      read_out := true;
    end if;
    if rising_edge(wr_clk) then
      assert last_wr = 0 ns or now - last_wr = 4 ns severity failure;
      last_wr := now;
      if rst = '1' then nw := nw + 1; end if;
      if wr_en = '1' and full /= '0' then log("write_blocked"); end if;
    end if;
    if rising_edge(rd_clk) then
      assert last_rd = 0 ns or now - last_rd = 8 ns severity failure;
      last_rd := now;
      if rst = '1' then nr := nr + 1; end if;
    end if;
  end process;
end architecture;
