----------------------------------------------------------------------------------
-- Company: 
-- Engineer: 
-- 
-- Create Date: 09/15/2016 08:04:39 PM
-- Design Name: 
-- Module Name: sim_gbe_stream - Behavioral
-- Project Name: 
-- Target Devices: 
-- Tool Versions: 
-- Description: 
-- 
-- Dependencies: 
-- 
-- Revision:
-- Revision 0.01 - File Created
-- Additional Comments:
-- 
----------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

-- Single-clock packet FIFO. Both clock inputs must be gmii_clk, as wired
-- in gbe_interface. Retirement and reservation use the same clock edge.
entity gbe_stream_buffer is
  port (
    rst : in std_logic;
    clk_a : in std_logic;
    wen_a : in std_logic;
    din_a : in std_logic_vector(31 downto 0);
    strobe_a : in std_logic;
    cancel_a : in std_logic := '0';

    busy : out std_logic;

    clk_b : in std_logic;
    dv_b : out std_logic;
    dout_b : out std_logic_vector(7 downto 0);
    rden_b : in std_logic;
    strobe_b : out std_logic;
    cksum : out std_logic_vector(15 downto 0);
    length : out std_logic_vector(15 downto 0);
    free : out std_logic_vector(15 downto 0);
    lost : out std_logic_vector(15 downto 0)
  );
end gbe_stream_buffer;

architecture Behavioral of gbe_stream_buffer is

 function htons(
    din : std_logic_vector(15 downto 0)
  ) return std_logic_vector is
    variable dout : std_logic_vector(15 downto 0);
  begin
    dout(7 downto 0) := din(15 downto 8);
    dout(15 downto 8) := din(7 downto 0);
    return dout;
  end;

  function nbits( n : integer ) return natural is
    variable i : natural;
  begin
    i := 0;
    while ( 2**i < n ) loop
      i := i + 1;
    end loop;
    return i;
  end function;

  component lfsr_n
  generic (
    width : integer := 4
  );
  port (
    rst : in std_logic;
    clk : in std_logic;
    en : in std_logic;
    dout : out std_logic_vector(width-1 downto 0);
    prev : out std_logic_vector(width-1 downto 0)
  );
  end component;

  constant buffer_size : positive := 65536;  -- 256 KiB, one word reserved
  constant pkt_buffer_size : positive := 512;
  constant addr_width : natural := nbits(buffer_size);
  constant pkt_addr_width : natural := nbits(pkt_buffer_size);

  -- ceil(5% of 65536) = 3277 words. The 2048-word start margin is
  -- independent of the protocol ceiling. IPv4 total length uses 13 bits
  -- including 20 IP and 8 UDP header bytes, leaving 2040 aligned words.
  constant reserve_words : positive := (buffer_size * 5 + 99) / 100;
  constant start_words : positive := reserve_words + 8192 / 4;
  constant payload_words : positive := (2**13 - 1 - 28) / 4;
  -- A 9-bit maximal LFSR repeats every 511 advances. Keep equality empty.
  constant max_queued : positive := pkt_buffer_size - 2;

  signal words_free : unsigned(addr_width-1 downto 0) := (others => '1');
  signal queued : unsigned(pkt_addr_width-1 downto 0) := (others => '0');
  signal packet_words : unsigned(10 downto 0) := (others => '0');
  signal sum : unsigned(15 downto 0) := (others => '0');
  signal lost_packets : unsigned(15 downto 0) := (others => '0');
  signal last_strobe, discard, packet_ready : std_logic := '0';
  signal packet_end, pkt_ram_we, pkt_ram_re, accept_word : std_logic;
  signal ram_we : std_logic := '0';
  signal ram_addr : unsigned(addr_width-1 downto 0);
  signal ram_data : std_logic_vector(31 downto 0);

  type ram_type is array(buffer_size-1 downto 0) of std_logic_vector(31 downto 0);
  type pkt_ram_type is array(pkt_buffer_size-1 downto 0) of std_logic_vector(31 downto 0);
  signal ram : ram_type;
  signal pkt_ram : pkt_ram_type;
  signal packet_data, read_data : std_logic_vector(31 downto 0);

  attribute syn_ramstyle : string;
  attribute syn_ramstyle of ram : signal is "no_rw_check";
  attribute syn_ramstyle of pkt_ram : signal is "no_rw_check";

  signal waddr, packet_start, raddr : unsigned(addr_width-1 downto 0) := (others => '0');
  signal saddr : unsigned(1 downto 0) := (others => '0');
  signal pkt_waddr, pkt_raddr : std_logic_vector(pkt_addr_width-1 downto 0);
  signal count : unsigned(15 downto 0) := (others => '0');
begin

  pkt_waddr_imp : lfsr_n
  generic map (
    width => pkt_addr_width
  )
  port map (
    rst => rst,
    clk => clk_a,
    en => pkt_ram_we,
    dout => pkt_waddr,
    prev => open
  );

  pkt_raddr_imp : lfsr_n
  generic map (
    width => pkt_addr_width
  )
  port map (
    rst => rst,
    clk => clk_b,
    en => pkt_ram_re,
    dout => pkt_raddr,
    prev => open
  );

  -- Keep capacity checks off the high-fanout RAM write enable. Charge
  -- each accepted word immediately. The last write reaches RAM no later
  -- than the separate strobe that publishes the descriptor.
  process (clk_a)
  begin
    if rising_edge(clk_a) then
      ram_we <= accept_word;
      ram_addr <= waddr;
      ram_data <= din_a;
      if ram_we = '1' then
        ram(to_integer(ram_addr)) <= ram_data;
      end if;
    end if;
  end process;

  process (clk_b)
  begin
    if rising_edge(clk_b) then
      -- The first read primes the RAM. Hold the last byte of a word
      -- if the consumer pauses after advancing raddr.
      if rden_b = '1' then
        read_data <= ram(to_integer(raddr));
      end if;
    end if;
  end process;

--
--  Infer dual port RAM for checksum/length
--

  process ( clk_a ) begin
    if ( clk_a'event and clk_a = '1' ) then
      if ( pkt_ram_we = '1' ) then
        pkt_ram(to_integer(unsigned(pkt_waddr))) <=
          "000" & std_logic_vector(packet_words) & "00" & std_logic_vector(sum);
      end if;
    end if;
  end process;

  process ( clk_b ) begin
    if ( clk_b'event and clk_b = '1' ) then
      packet_data <= pkt_ram(to_integer(unsigned(pkt_raddr)));
    end if;
  end process;

  -- A packet ends with a separate strobe. The next subevent may start
  -- on that very edge, so include the descriptor still being committed.
  -- The free count already includes every previous write. Even allowing
  -- two in-flight words, 5325 - 2 - 2040 = 3283, above the hard reserve.
  packet_end <= strobe_a and not last_strobe;
  busy <= '1' when rst = '1' or words_free < start_words or
                   queued >= max_queued or (queued = max_queued-1 and packet_end = '1')
          else '0';

  -- A producer ignoring busy or violating framing must never publish
  -- a prefix or leave unreferenced words in front of a future packet.
  accept_word <= '1' when rst = '0' and cancel_a = '0' and wen_a = '1' and strobe_a = '0' and
                     discard = '0' and packet_words < payload_words and
                     words_free > reserve_words and queued < max_queued else '0';
  pkt_ram_we <= '1' when rst = '0' and packet_end = '1' and wen_a = '0' and
                         discard = '0' and packet_words /= 0 and queued < max_queued else '0';

  process (clk_a)
    variable new_sum : unsigned(18 downto 0);
    variable available : unsigned(words_free'range);
  begin
    if rising_edge(clk_a) then
      if rst = '1' then
        words_free <= (others => '1');
        queued <= (others => '0');
        packet_words <= (others => '0');
        sum <= (others => '0');
        waddr <= (others => '0');
        packet_start <= (others => '0');
        last_strobe <= '0';
        discard <= '0';
        lost_packets <= (others => '0');
      else
        last_strobe <= strobe_a;

        -- Only the actual descriptor advances change the population.
        -- The synchronous RAM still holds the retiring descriptor here.
        if pkt_ram_we = '1' and pkt_ram_re = '0' then
          queued <= queued + 1;
        elsif pkt_ram_we = '0' and pkt_ram_re = '1' then
          queued <= queued - 1;
        end if;
        available := words_free;
        if pkt_ram_re = '1' then
          available := available + unsigned(packet_data(31 downto 18));
        end if;

        if packet_end = '1' or cancel_a = '1' then
          if pkt_ram_we = '1' then
            packet_start <= waddr;
          elsif packet_end = '1' or packet_words /= 0 or discard = '1' or wen_a = '1' then
            -- Count a rejected strobe or a canceled partial packet once.
            -- An idle reset must not affect committed descriptors or losses.
            waddr <= packet_start;
            available := available + packet_words;
            if lost_packets /= x"ffff" then
              lost_packets <= lost_packets + 1;
            end if;
          end if;
          packet_words <= (others => '0');
          sum <= (others => '0');
          discard <= '0';
        elsif accept_word = '1' then
          waddr <= waddr + 1;
          available := available - 1;
          packet_words <= packet_words + 1;
          new_sum := "000" & sum;
          new_sum := new_sum + unsigned(htons(din_a(15 downto 0)));
          new_sum := new_sum + unsigned(htons(din_a(31 downto 16)));
          new_sum := ("000" & new_sum(15 downto 0)) + new_sum(18 downto 16);
          new_sum := ("000" & new_sum(15 downto 0)) + new_sum(18 downto 16);
          sum <= new_sum(15 downto 0);
        elsif wen_a = '1' then
          discard <= '1';
        end if;
        words_free <= available;
      end if;
    end if;
  end process;

  process (clk_b)
  begin
    if rising_edge(clk_b) then
      strobe_b <= '0';
      pkt_ram_re <= '0';
      if rst = '1' then
        packet_ready <= '0';
        raddr <= (others => '0');
        saddr <= (others => '0');
        count <= (others => '0');
      else
        -- Wait for the synchronous descriptor RAM after advancing the
        -- read pointer. A held read request must not replay the old length.
        if pkt_waddr /= pkt_raddr and pkt_ram_re = '0' then
          packet_ready <= '1';
        else
          packet_ready <= '0';
        end if;
        if rden_b = '1' and packet_ready = '1' then
          if count = 0 then
            count <= unsigned(packet_data(31 downto 16));
            saddr <= "00";
          else
            count <= count - 1;
            saddr <= saddr + 1;
            if saddr = "10" then
              raddr <= raddr + 1;
            end if;
            if count = 1 then
              packet_ready <= '0';
              strobe_b <= '1';
              pkt_ram_re <= '1';
            end if;
          end if;
        end if;
      end if;
    end if;
  end process;

  dv_b <= packet_ready;
  free <= std_logic_vector(words_free);
  lost <= std_logic_vector(lost_packets);

  dout_b <= read_data(7 downto 0) when saddr = "00" else
            read_data(15 downto 8) when saddr = "01" else
            read_data(23 downto 16) when saddr = "10" else
            read_data(31 downto 24);
  cksum <= packet_data(15 downto 0);
  length <= packet_data(31 downto 16);

end Behavioral;
