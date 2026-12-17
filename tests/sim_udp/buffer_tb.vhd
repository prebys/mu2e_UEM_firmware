library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity buffer_tb is
end entity;

architecture test of buffer_tb is
  subtype word_t is std_logic_vector(31 downto 0);
  signal clk, wren, publish, cancel, rden : std_logic := '0';
  signal rst : std_logic := '1';
  signal din : word_t;
  signal dout : std_logic_vector(7 downto 0);
  signal busy, valid, done : std_logic;
  signal length, free, lost : std_logic_vector(15 downto 0);

  function pattern(packet, idx : natural) return word_t is
  begin
    return std_logic_vector(to_unsigned(packet * 65536 + idx, 32)) xor x"81bb7d51";
  end function;
begin
  clk <= not clk after 4 ns;

  dut : entity work.gbe_stream_buffer
    port map (
      rst => rst, clk_a => clk, wen_a => wren, din_a => din, strobe_a => publish, cancel_a => cancel,
      busy => busy, clk_b => clk, dv_b => valid, dout_b => dout, rden_b => rden,
      strobe_b => done, cksum => open, length => length, free => free, lost => lost
    );

  process
    procedure tick is
    begin
      wait until falling_edge(clk);
    end procedure;

    procedure reset is
    begin
      rst <= '1';
      tick;
      rst <= '0';
      tick;
      assert free = x"ffff" and valid = '0' and busy = '0' and lost = x"0000" severity failure;
    end procedure;

    procedure write_words(id, n : natural) is
    begin
      wren <= '1';
      for i in 0 to n-1 loop
        din <= pattern(id, i);
        tick;
      end loop;
      wren <= '0';
    end procedure;

    procedure commit is
    begin
      publish <= '1';
      tick;
      publish <= '0';
      tick;
    end procedure;

    procedure send(id, n : natural) is
    begin
      assert busy = '0' report "packet start blocked" severity failure;
      write_words(id, n);
      commit;
    end procedure;

    -- One priming cycle, then one byte per accepted read. Pause after any
    -- byte, including when the next RAM word has already been addressed.
    procedure receive(id, n : natural; simultaneous : boolean := false; abort_partial : boolean := false) is
      variable want : word_t;
    begin
      assert valid = '1' and unsigned(length) = n * 4 report "missing/wrong descriptor" severity failure;
      rden <= '1';
      tick;
      for i in 0 to n-1 loop
        want := pattern(id, i);
        for j in 0 to 3 loop
          if (i + j + id) mod 37 = 0 then
            rden <= '0';
            tick;
            tick;
            rden <= '1';
          end if;
          assert done = '0' and dout = want(8*j+7 downto 8*j)
            report "wrong packet/word/byte " & integer'image(id) & "/" &
                   integer'image(i) & "/" & integer'image(j) severity failure;
          tick;
        end loop;
      end loop;
      rden <= '0';
      assert done = '1' report "missing final byte strobe" severity failure;
      if simultaneous then
        publish <= '1';
      elsif abort_partial then
        cancel <= '1';
      end if;
      tick;
      publish <= '0';
      cancel <= '0';
      tick;
      assert done = '0' severity failure;
    end procedure;
  begin
    reset;
    -- The descriptor is published only after a separate, valid strobe.
    send(1, 2);
    write_words(2, 2041);
    receive(1, 2, true);  -- retire a packet while rolling back an oversize one
    assert free = x"ffff" and valid = '0' and unsigned(lost) = 1 severity failure;
    send(3, 5);
    write_words(4, 1);
    wren <= '1';
    publish <= '1';
    tick;
    wren <= '0';
    tick;  -- holding a strobe must not count a second loss
    publish <= '0';
    tick;
    assert unsigned(lost) = 2 and unsigned(free) = 65530 severity failure;
    send(5, 1);
    receive(3, 5);
    receive(5, 1);
    assert free = x"ffff" and valid = '0' severity failure;
    report "PASS malformed/8164-byte rollback and simultaneous credit return";

    reset;
    send(1, 3);
    write_words(2, 5);
    -- Cancel with the previous RAM write pending and another word offered.
    wren <= '1';
    cancel <= '1';
    tick;
    wren <= '0';
    tick;  -- no double loss on an idle cancel
    cancel <= '0';
    assert unsigned(free) = 65532 and unsigned(lost) = 1 severity failure;
    send(3, 7);  -- overwrite the canceled payload, including the pending write
    receive(1, 3);
    receive(3, 7);
    assert free = x"ffff" and valid = '0' and unsigned(lost) = 1 severity failure;

    -- A valid completion takes precedence. Cancel an unrelated partial
    -- packet on the same edge that the consumer retires this descriptor.
    write_words(4, 5);
    publish <= '1';
    cancel <= '1';
    tick;
    publish <= '0';
    tick;
    cancel <= '0';
    assert unsigned(free) = 65530 and unsigned(lost) = 1 severity failure;
    write_words(5, 4);
    receive(4, 5, abort_partial => true);
    assert free = x"ffff" and valid = '0' and unsigned(lost) = 2 severity failure;
    send(6, 6);
    receive(6, 6);
    assert free = x"ffff" and valid = '0' and unsigned(lost) = 2 severity failure;
    report "PASS forced cancel during write, commit, retirement and idle";

    reset;
    for id in 1 to 29 loop
      send(id, 2040);
    end loop;
    send(30, 1050);
    assert unsigned(free) = 5325 and busy = '0' severity failure;
    write_words(31, 1);
    assert unsigned(free) = 5324 and busy = '1' severity failure;
    -- Finish a full 8160-byte packet despite busy rising mid-packet.
    wren <= '1';
    for i in 1 to 2039 loop
      din <= pattern(31, i);
      tick;
    end loop;
    wren <= '0';
    commit;
    assert unsigned(free) = 3285 and lost = x"0000" severity failure;

    -- Deliberately violate the start hold to test the independent hard
    -- boundary. A ninth word would put the reserve below 3277.
    write_words(32, 9);
    assert unsigned(free) = 3277 and lost = x"0000" severity failure;
    commit;
    assert unsigned(free) = 3285 and unsigned(lost) = 1 severity failure;
    write_words(33, 8);
    commit;
    assert unsigned(free) = 3277 and unsigned(lost) = 1 severity failure;
    write_words(34, 1);
    commit;
    assert unsigned(free) = 3277 and unsigned(lost) = 2 severity failure;
    receive(1, 2040);
    assert unsigned(free) = 5317 and busy = '1' severity failure;
    receive(2, 2040);
    assert unsigned(free) = 7357 and busy = '0' severity failure;
    send(35, 2040);
    for id in 3 to 29 loop
      receive(id, 2040);
    end loop;
    send(36, 2040);  -- crosses the payload RAM address wrap
    receive(30, 1050);
    receive(31, 2040);
    receive(33, 8);
    receive(35, 2040);
    receive(36, 2040);
    assert free = x"ffff" and unsigned(lost) = 2 and valid = '0' severity failure;
    report "PASS wait at 5324, start at 5325, reserve 3277, wrap, stalls and drain";

    reset;
    for id in 1 to 509 loop
      send(id, 2);
    end loop;
    write_words(510, 2);
    assert busy = '0' severity failure;
    publish <= '1';
    wait for 1 ns;
    assert busy = '1' report "missing look-ahead for descriptor 510" severity failure;
    tick;
    publish <= '0';
    tick;
    assert valid = '1' and busy = '1' and unsigned(free) = 64515 and unsigned(lost) = 0 severity failure;
    -- Start illegally, then drain a descriptor before the failed packet
    -- ends. This packet must not reappear as a suffix after the drain.
    write_words(511, 1);
    receive(1, 2);
    write_words(511, 3);
    commit;
    assert unsigned(lost) = 1 and busy = '0' and unsigned(free) = 64517 severity failure;
    write_words(512, 2);
    receive(2, 2, true);
    assert busy = '0' and unsigned(free) = 64517 severity failure;
    send(513, 2);
    assert busy = '1' severity failure;
    for id in 3 to 510 loop
      receive(id, 2);
    end loop;
    receive(512, 2);
    receive(513, 2);
    assert free = x"ffff" and valid = '0' and unsigned(lost) = 1 severity failure;
    report "PASS pending descriptor, alias prevention, simultaneous push/pop and recovery";

    -- Saturate the rejection count on empty strobes and ensure it sticks.
    for attempt in 1 to 65537 loop
      commit;
    end loop;
    assert lost = x"ffff" and free = x"ffff" and valid = '0' severity failure;
    send(1, 2);
    write_words(2, 5);
    rden <= '1';
    tick;
    tick;
    rden <= '0';
    reset;  -- partial read and unpublished write
    send(3, 3);
    receive(3, 3);
    assert free = x"ffff" and valid = '0' and unsigned(lost) = 0 severity failure;
    report "PASS loss saturation, reset with pending data and clean restart";
    std.env.finish;
  end process;
end architecture;
