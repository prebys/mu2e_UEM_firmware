-- Preserve the six-word area format without stalling the ADC detector.
-- Alternate complete areas between two existing 64-to-32 FIFO instances.
-- Each bank needs 3 write clocks. Full areas close >=12 samples apart
-- (8 opening + 4 release), with at most one shorter final cut per gate.
library ieee;
use ieee.std_logic_1164.all;

entity recycled_area_fifo is
  port (
    rst, wr_clk, wr_en : in std_logic;
    frame : in std_logic_vector(191 downto 0);
    rd_clk, rd_en : in std_logic;
    valid : out std_logic;
    dout : out std_logic_vector(31 downto 0)
  );
end entity;

architecture rtl of recycled_area_fifo is
  component peakhigh_fifo
    port (
      rst, wr_clk : in std_logic;
      full : out std_logic;
      din : in std_logic_vector(63 downto 0);
      wr_en, rd_clk : in std_logic;
      empty, valid : out std_logic;
      dout : out std_logic_vector(31 downto 0);
      rd_en : in std_logic
    );
  end component;
  type frames is array (0 to 1) of std_logic_vector(191 downto 0);
  type words is array (0 to 1) of std_logic_vector(31 downto 0);
  type counts is array (0 to 1) of natural range 0 to 3;
  signal pending : frames;
  signal beats : counts := (others => 0);
  signal data : words;
  signal push, pop, full, empty, ready : std_logic_vector(0 to 1);
  signal write_bank, read_bank : natural range 0 to 1 := 0;
  signal word_index : natural range 0 to 5 := 0;
  -- Reserve whole records. 5461*3 uses 16383 writes per bank.
  constant capacity : positive := 2 * (16384 / 3);
  signal accepted : natural range 0 to capacity := 0;
  signal read_reset : std_logic_vector(1 downto 0) := "11";
  attribute ASYNC_REG : string;
  attribute ASYNC_REG of read_reset : signal is "TRUE";
begin
  banks : for i in 0 to 1 generate
    push(i) <= '1' when beats(i) > 0 and rst = '0' else '0';
    pop(i) <= rd_en when read_bank = i and read_reset(1) = '0' else '0';
    storage : peakhigh_fifo
      port map (
        rst => rst, wr_clk => wr_clk, full => full(i),
        din => pending(i)(191 downto 128), wr_en => push(i),
        rd_clk => rd_clk, empty => empty(i), valid => ready(i),
        dout => data(i), rd_en => pop(i)
      );
  end generate;

  process(wr_clk)
  begin
    if rising_edge(wr_clk) then
      if rst = '1' then
        beats <= (others => 0);
        write_bank <= 0;
        accepted <= 0;
      else
        for i in 0 to 1 loop
          if beats(i) > 0 then
            assert full(i) = '0' report "area FIFO full during record" severity failure;
            pending(i) <= pending(i)(127 downto 0) & x"0000000000000000";
            beats(i) <= beats(i) - 1;
          end if;
        end loop;
        if wr_en = '1' and accepted < capacity then
          assert beats(write_bank) <= 1 report "area serializer overrun" severity failure;
          pending(write_bank) <= frame;
          beats(write_bank) <= 3;
          write_bank <= 1 - write_bank;
          accepted <= accepted + 1;
        end if;
      end if;
    end if;
  end process;

  -- Reset both sequence counters at the gate boundary, never at a
  -- subevent boundary. Release the read side on its own clock.
  process(rd_clk, rst)
  begin
    if rst = '1' then
      read_reset <= "11";
    elsif rising_edge(rd_clk) then
      read_reset <= read_reset(0) & '0';
    end if;
  end process;

  process(rd_clk)
  begin
    if rising_edge(rd_clk) then
      if read_reset(1) = '1' then
        read_bank <= 0;
        word_index <= 0;
      elsif rd_en = '1' and empty(read_bank) = '0' then
        if word_index = 5 then
          word_index <= 0;
          read_bank <= 1 - read_bank;
        else
          word_index <= word_index + 1;
        end if;
      end if;
    end if;
  end process;

  -- Standard-read valid follows the request, including across bank changes.
  valid <= ready(0) or ready(1);
  dout <= data(0) when ready(0) = '1' else data(1);
end architecture;
