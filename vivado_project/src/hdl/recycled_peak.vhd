-- Recycled v2, four consecutive signed transport words per ADC clock.
-- One ADC code is 16 transport units. Preserve all bits for comparisons,
-- heights and sums. The reference and all extrema are local to one gate.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity recycled_peak is
  port (
    clk, rst, clear_fifo, inwr : in std_logic;
    sample0, sample1, sample2, sample3 : in std_logic_vector(15 downto 0);
    threshold : in std_logic_vector(15 downto 0);
    fifo_reset, height_valid, area_valid : out std_logic;
    height_word : out std_logic_vector(63 downto 0);
    area_frame : out std_logic_vector(191 downto 0)
  );
end entity;

architecture rtl of recycled_peak is
  constant code : positive := 16;
  constant contrast : positive := 9 * code;
  constant prominence : positive := 16 * code;
  constant band : positive := 6 * code;
  constant recycle_delay : positive := 24;
  subtype sample is integer range -32768 to 32767;
  type samples is array (natural range <>) of sample;
  subtype tick is unsigned(31 downto 0);
  subtype stamp is unsigned(33 downto 0); -- wire tick & lane
  subtype sum32 is signed(31 downto 0);

  -- Reduce the eight opening words in a tree before the stateful stage.
  -- Track the crest AFTER the earliest minimum for subsequent splits.
  type segment is record
    total, through_min : integer range -262144 to 262143;
    minimum, maximum, crest : sample;
    age : natural range 0 to 7;
    below : natural range 0 to 8;
  end record;
  type segments is array (natural range <>) of segment;

  function join(older, newer : segment) return segment is
    variable s : segment;
  begin
    s.total := older.total + newer.total;
    s.below := older.below + newer.below;
    s.maximum := older.maximum;
    if newer.maximum > s.maximum then s.maximum := newer.maximum; end if;
    if older.minimum <= newer.minimum then
      s.minimum := older.minimum;
      s.age := older.age;
      s.through_min := older.through_min;
      s.crest := older.crest;
      if newer.maximum > s.crest then s.crest := newer.maximum; end if;
    else
      s.minimum := newer.minimum;
      s.age := newer.age;
      s.through_min := older.total + newer.through_min;
      s.crest := newer.crest;
    end if;
    return s;
  end function;

  signal front : segments(0 to 3);
  signal current, delayed : samples(0 to 3);
  signal gate : std_logic := '0';
  signal split_level : sample;
  signal release_level : integer range -32768 to 32807;
begin
  windows : process(clk)
    variable history : samples(0 to 12);
    variable input : samples(0 to 3);
    variable tree : segments(1 to 15);
    variable level : sample;
    variable v : sample;
  begin
    if rising_edge(clk) then
      fifo_reset <= clear_fifo;
      gate <= inwr and not rst;
      if rst = '1' or inwr = '0' then
        history := (others => 0);
      else
        if gate = '0' then
          fifo_reset <= '1';
          level := to_integer(signed(threshold));
          split_level <= level;
          release_level <= level + 40;
        end if;
        input := (to_integer(signed(sample0)), to_integer(signed(sample1)),
                  to_integer(signed(sample2)), to_integer(signed(sample3)));
        for lane in 0 to 3 loop
          history(1 to 12) := history(0 to 11);
          history(0) := input(lane);
          current(lane) <= input(lane);
          delayed(lane) <= history(12);
          for j in 0 to 7 loop
            v := history(7 - j);
            tree(8 + j) := (v, v, v, v, v, 7 - j, 0);
            if v < level + 40 then tree(8 + j).below := 1; end if;
          end loop;
          for j in 7 downto 1 loop
            tree(j) := join(tree(2*j), tree(2*j+1));
          end loop;
          front(lane) <= tree(1);
        end loop;
      end if;
    end if;
  end process;

  detector : process(clk)
    variable wire_tick, first_tick : tick;
    variable pos, valley_pos, min_pos : stamp;
    variable reference : samples(0 to 31);
    variable base : integer range -1048576 to 1048575;
    variable eligible : bit_vector(0 to 12);
    variable recycled, live, admit : boolean;
    variable warmup : natural range 0 to 43;
    variable holdoff : natural range 0 to recycle_delay + 8;
    variable rearm, quiet : natural range 0 to 3;
    variable age : natural range 0 to 8;
    variable valley, crest, area_min, x, candidate : sample;
    variable total, partial, tentative : sum32;
    variable hv, av : boolean;
    variable f : segment;

    procedure emit_height is
      variable t : tick;
    begin
      assert not hv report "two heights in one quartet" severity failure;
      hv := true;
      t := valley_pos(33 downto 2);
      height_word <= "01" & std_logic_vector(valley_pos(1 downto 0)) &
                     std_logic_vector(t(27 downto 0)) & x"000" &
                     std_logic_vector(t(31 downto 28)) & std_logic_vector(to_signed(valley, 16));
    end procedure;

    procedure finish_area(end_tick : tick) is
    begin
      emit_height;
      assert not av report "two areas in one quartet" severity failure;
      av := true;
      area_frame <= x"1111" & std_logic_vector(to_signed(area_min, 16)) &
                    std_logic_vector(total) & std_logic_vector(partial) &
                    std_logic_vector(min_pos(33 downto 2)) &
                    std_logic_vector(first_tick) & std_logic_vector(end_tick);
      live := false;
    end procedure;
  begin
    if rising_edge(clk) then
      hv := false;
      av := false;
      if rst = '1' or gate = '0' then
        if rst = '0' and live then
          -- A gate cut includes any unconfirmed tail of one to three words.
          total := total + tentative;
          finish_area(wire_tick);
        end if;
        wire_tick := to_unsigned(2, 32);
        warmup := 0;
        eligible := (others => '0');
        reference := (others => 0);
        base := 0;
        recycled := false;
        holdoff := 0;
        rearm := 0;
        live := false;
      else
        for lane in 0 to 3 loop
          pos := wire_tick & to_unsigned(lane, 2);
          x := current(lane);
          f := front(lane);
          -- The candidate trails the front by 12 samples (8 + 4 guard).
          -- Entry can still invalidate the seven immediately preceding words.
          eligible(1 to 12) := eligible(0 to 11);
          if live then eligible(0) := '0'; else eligible(0) := '1'; end if;
          candidate := delayed(lane);
          admit := eligible(12) = '1' and holdoff = 0;
          if recycled then
            admit := admit and 32 * candidate >= base - 32 * band and
                               32 * candidate <= base + 32 * band;
          end if;
          if admit then
            base := base + candidate - reference(31);
            reference(1 to 31) := reference(0 to 30);
            reference(0) := candidate;
          end if;
          if holdoff > 0 then holdoff := holdoff - 1; end if;

          if not live then
            if rearm > 0 then
              rearm := rearm - 1;
            elsif warmup = 43 and base - 4*f.total >= 32*contrast and
                  f.below >= 4 and x < release_level then
              live := true;
              eligible(0 to 7) := (others => '0');
              -- The area spans [pos-7, stop). Wire bounds enclose it in
              -- whole quartets. The actual sums use sample boundaries.
              first_tick := resize(shift_right(pos - 7, 2), 32);
              total := to_signed(f.total, 32);
              partial := to_signed(f.through_min, 32);
              area_min := f.minimum;
              min_pos := pos - f.age;
              valley := area_min;
              valley_pos := min_pos;
              crest := f.crest;
              age := f.age;
              quiet := 0;
              tentative := (others => '0');
            end if;
          else
            if age < 8 then age := age + 1; end if;
            if x > release_level then
              if x > crest then crest := x; end if;
              if quiet = 3 then
                -- stop = pos-3, ceil(stop/4) = floor(pos/4).
                finish_area(wire_tick);
                rearm := 3; -- prevent overlap of the next opening window
                recycled := true;
                -- First admissible word is stop+24, tested 12 samples
                -- later. This timer gates recycling only, never detection.
                holdoff := recycle_delay + 8;
              else
                quiet := quiet + 1;
                tentative := tentative + to_signed(x, 32);
              end if;
            else
              total := total + tentative + to_signed(x, 32);
              quiet := 0;
              tentative := (others => '0');
              if x < area_min then
                area_min := x;
                min_pos := pos;
                partial := total;
              end if;
              -- Multiple local heights can share one global area minimum.
              if age = 8 and x < split_level and
                 crest - valley >= prominence and crest - x >= prominence then
                emit_height;
                valley := x;
                valley_pos := pos;
                crest := x;
                age := 0;
              elsif x < valley then
                valley := x;
                valley_pos := pos;
                crest := x;
                age := 0;
              elsif x > crest then
                crest := x;
              end if;
            end if;
          end if;
          if warmup < 43 then warmup := warmup + 1; end if;
        end loop;
        wire_tick := wire_tick + 1;
      end if;
      height_valid <= '0';
      area_valid <= '0';
      if hv then height_valid <= '1'; end if;
      if av then area_valid <= '1'; end if;
    end if;
  end process;
end architecture;
