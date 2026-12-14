library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity bench_fifo is
  generic (write_words : positive; depth_words : positive);
  port (
    rst, wr_clk : in std_logic;
    full : out std_logic;
    din : in std_logic_vector(32 * write_words - 1 downto 0);
    wr_en, rd_clk : in std_logic;
    valid, empty : out std_logic;
    dout : out std_logic_vector(31 downto 0);
    rd_en : in std_logic
  );
end entity;

architecture model of bench_fifo is
begin
  -- A standard-read FIFO with registered valid, MSW first on the 64-bit write.
  -- The bench preloads a gate before readout, so it never relies on flag CDC.
  process (rst, wr_clk, rd_clk)
    type memory_t is array (0 to depth_words - 1) of std_logic_vector(31 downto 0);
    variable memory : memory_t;
    variable head, tail : natural := 0;
  begin
    if rst = '1' then
      if tail > head then
        report "FIFO_FLUSH " & integer'image(to_integer(unsigned(memory(head)(25 downto 24))))
          & " " & integer'image(write_words) & " " & integer'image(tail - head);
      end if;
      head := 0;
      tail := 0;
      valid <= '0';
      dout <= (others => '0');
    else
      if rising_edge(rd_clk) then
        valid <= '0';
        if rd_en = '1' and head < tail then
          dout <= memory(head);
          head := head + 1;
          valid <= '1';
        end if;
      end if;
      if rising_edge(wr_clk) and wr_en = '1' then
        assert tail + write_words <= depth_words report "test FIFO capacity exceeded" severity failure;
        for word_index in 0 to write_words - 1 loop
          memory(tail + word_index) := din(din'left - 32 * word_index downto din'left - 32 * word_index - 31);
        end loop;
        tail := tail + write_words;
      end if;
    end if;
    full <= '1' when tail + write_words > depth_words else '0';
    empty <= '1' when head = tail else '0';
  end process;
end architecture;

library ieee;
use ieee.std_logic_1164.all;

entity peakhigh_fifo is
  port (
    rst, wr_clk : in std_logic;
    full : out std_logic;
    din : in std_logic_vector(63 downto 0);
    wr_en, rd_clk : in std_logic;
    empty, valid : out std_logic;
    dout : out std_logic_vector(31 downto 0);
    rd_en : in std_logic
  );
end entity;

architecture model of peakhigh_fifo is
begin
  fifo : entity work.bench_fifo
    generic map (write_words => 2, depth_words => 32768)
    port map (rst, wr_clk, full, din, wr_en, rd_clk, valid, empty, dout, rd_en);
end architecture;

library ieee;
use ieee.std_logic_1164.all;

entity sumarea_fifo is
  port (
    rst, wr_clk : in std_logic;
    full : out std_logic;
    din : in std_logic_vector(31 downto 0);
    wr_en, rd_clk : in std_logic;
    valid, empty : out std_logic;
    dout : out std_logic_vector(31 downto 0);
    rd_en : in std_logic
  );
end entity;

architecture model of sumarea_fifo is
begin
  fifo : entity work.bench_fifo
    generic map (write_words => 1, depth_words => 65536)
    port map (rst, wr_clk, full, din, wr_en, rd_clk, valid, empty, dout, rd_en);
end architecture;

library ieee;
use ieee.std_logic_1164.all;

entity sumarea_module is
  port (
    rst, clk_a, inwr, startplus : in std_logic;
    datain_org0, datain_org1, datain_org2, datain_org3 : in std_logic_vector(15 downto 0);
    ithr : in std_logic_vector(31 downto 0);
    inbusy, clk_b : in std_logic;
    wrdata : out std_logic;
    outevent_number, sumpeak_out : out std_logic_vector(31 downto 0);
    orst, owr_peak_sum : out std_logic;
    dout_sum : out std_logic_vector(31 downto 0);
    owr_peak_height : out std_logic;
    dout_height : out std_logic_vector(63 downto 0)
  );
end entity;

architecture stimulus of sumarea_module is
begin
  -- Inject already-formed records. The peakfinding unit still owns both FIFO read ports.
  orst <= rst;
  dout_height <= datain_org1 & datain_org0 & datain_org3 & datain_org2;
  dout_sum <= datain_org1 & datain_org0;
  owr_peak_height <= inwr when datain_org1(15 downto 12) = x"1" else '0';
  owr_peak_sum <= inwr when datain_org1(15 downto 12) = x"2" else '0';
  wrdata <= '0';
  outevent_number <= (others => '0');
  sumpeak_out <= (others => '0');
end architecture;
