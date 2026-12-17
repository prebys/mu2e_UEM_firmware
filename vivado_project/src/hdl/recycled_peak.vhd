-- Four-lane pipelined Recycled v2 for the v29.12 integration test.
-- Signed transport units including low bits. Gate-relative ticks start at 2.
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

architecture pipeline of recycled_peak is
  subtype word is integer range -32768 to 32767;
  type samples is array(integer range <>) of word;
  subtype quad is samples(0 to 3);
  subtype flags is bit_vector(0 to 3);
  type blocks is array(positive range <>) of quad;
  subtype tag is unsigned(31 downto 0);
  type tags is array(1 to 11) of tag;
  subtype limit is integer range -32768 to 32807;

  -- Each call has constant indices. h(1) holds the preceding quartet.
  function tap(data: blocks; lag: positive; pos: integer) return word is
    constant lane : natural := pos mod 4;
  begin
    return data(lag - (pos-lane)/4)(lane);
  end function;
  signal threshold_q : word := -100;
  signal release_q : limit := -60;
  signal was_valid, restart : std_logic := '0';
  -- PG057 pp. 127, 129: 3 slow clocks high, 6 low. Each 8 ns GMII
  -- period spans two ADC ticks. These counts assume 250/125 MHz.
  constant reset_ticks : positive := 6;
  constant gap_ticks : positive := 12;
  signal reset_left : natural range 0 to gap_ticks-1 := 0;
  signal fifo_rst_q, reset_pending : std_logic := '0';
  signal valid : std_logic_vector(1 to 11) := (others=>'0');
  signal h : blocks(1 to 11) := (others=>(others=>64));
  signal marks : flags := "0000";
  type nums is array(integer range <>) of integer range -1048576 to 1053183;
  type counts is array(integer range <>) of integer range 0 to 8;
  type masks is array(0 to 3) of bit_vector(1 to 7);
  signal two:nums(-6 to 3):=(others=>0);
  signal four:nums(-4 to 3):=(others=>0);
  signal eight,front:nums(0 to 3):=(others=>0);
  signal n2:counts(-6 to 3):=(others=>0);
  signal n4:counts(-4 to 3):=(others=>0);
  signal n8:counts(0 to 3):=(others=>0);
  signal fell:masks:=(others=>(others=>'0'));
  signal strong2,strong3,strong4,strong5,quiet4,quiet5,shape,passes:flags:="0000";
  signal fifo:nums(0 to 7):=(others=>0);
  signal q8:nums(0 to 3):=(others=>0);
  signal q16:nums(0 to 1):=(others=>0);
  signal base,ab,cd,block_sum:integer range -1048576 to 1053183:=0;
  signal bands:flags:="0000";
  signal warmed:bit_vector(0 to 3):="0000";
  signal count:natural range 0 to 8:=0;
  signal live,recent,recycled:bit:='0';
  signal wait_count:natural range 0 to 7:=0;

  function low(x:word; level:limit) return natural is
  begin
    if x < level then return 1;else return 0;end if;
  end function;
  constant age : positive := 9;
  signal t,raw_tick,integrate_tick,block_tick : tag := to_unsigned(2,32);
  signal ticks : tags := (others=>to_unsigned(2,32));
  signal accept,qualify,win : flags := "0000";
  signal around : bit_vector(0 to 11) := (others=>'0');
  signal raw : quad := (others=>64);
  signal history : bit_vector(1 to 9) := (others=>'0');
  signal active,hit : bit := '0';
  signal a_valid,b_valid : std_logic := '0';
  signal running,partial : signed(31 downto 0) := (others=>'0');
  signal lowest : word := 0;
  signal first_tick,last_tick,min_tick : tag := (others=>'0');
  type piece is record
    sum,through : integer range -131072 to 131071;
    val : word;
  end record;
  signal left,right,group_data : piece := (0,0,0);

  function pair(a,b:word) return piece is
  begin
    if a<=b then return (a+b,a,a);end if;
    return (a+b,a+b,b);
  end function;
begin
  restart <= rst or clear_fifo or (inwr and not was_valid);
  -- Gate tick 0 captures the first quartet AND requests a FIFO reset.
  -- Stretch only the FIFO pins, never restart or inwr. The detector must
  -- keep filling its pipeline, with the original gate-relative timestamps.
  -- rst also includes the trigger's pre-gate reset, so it must not request
  -- a second FIFO pulse. clear_fifo covers startup, zero gates and recovery.
  fifo_reset <= fifo_rst_q;
  process(clk)
    variable request : std_logic;
  begin
    if rising_edge(clk) then
      request := clear_fifo or (inwr and not was_valid);
      if fifo_rst_q='1' then
        -- Keep a long software clear asserted until the source releases it.
        if reset_left > 0 then
          reset_left <= reset_left - 1;
        elsif request='0' then
          fifo_rst_q <= '0';
          reset_left <= gap_ticks - 1;
        end if;
      elsif reset_left > 0 then
        -- A rapid rearm can arrive before 48 ns have elapsed. Defer
        -- only the FIFO request, never the first incoming ADC sample.
        reset_left <= reset_left - 1;
        reset_pending <= reset_pending or request;
      elsif request='1' or reset_pending='1' then
        fifo_rst_q <= '1';
        reset_left <= reset_ticks - 1;
        reset_pending <= '0';
      end if;
    end if;
  end process;

  process(clk)
  begin
    if rising_edge(clk) then
      was_valid <= inwr;
      if inwr='1' and was_valid='0' then
        threshold_q <= to_integer(signed(threshold));
        release_q <= to_integer(signed(threshold))+40;
      end if;
      if inwr='1' then t<=t+1;else t<=to_unsigned(2,32);end if;
      ticks(1)<=t;
      ticks(2 to 11)<=ticks(1 to 10);
      valid(1)<=inwr;
      valid(2 to 11)<=valid(1 to 10);
      h(2 to 11)<=h(1 to 10);
      if inwr='1' then
        h(1)<=(to_integer(signed(sample0)),to_integer(signed(sample1)),
               to_integer(signed(sample2)),to_integer(signed(sample3)));
      else
        h(1)<=(others=>64);
      end if;
      around(0 to 7)<=around(4 to 11);
      if restart='1' then
        valid(2 to 11)<=(others=>'0');
        around(0 to 7)<=(others=>'0');
      end if;
      if rst='1' or clear_fifo='1' then
        was_valid<='0';
        valid(1)<='0';
        t<=to_unsigned(2,32);
      end if;
    end if;
  end process;
  around(8 to 11)<=marks;
  -- Sliding eight-sample test, one result for each possible end lane.
  process(clk)
  begin
    if rising_edge(clk) then
      for j in two'range loop
        two(j)<=tap(h,1,j-1)+tap(h,1,j);
        n2(j)<=low(tap(h,1,j-1),release_q)+low(tap(h,1,j),release_q);
      end loop;
      for j in four'range loop
        four(j)<=two(j-2)+two(j);
        n4(j)<=n2(j-2)+n2(j);
      end loop;
      for k in 0 to 3 loop
        eight(k)<=four(k-4)+four(k);
        n8(k)<=n4(k-4)+n4(k);
        front(k)<=4*eight(k)+32*9*16;
        shape(k)<='0';
        if n8(k)>=4 and h(4)(k)< release_q then shape(k)<='1';end if;
        passes(k)<='0';
        if warmed(3)='1' and valid(5)='1' and shape(k)='1' and base>=front(k) then
          passes(k)<='1';
        end if;
        -- A new dip in a live area must show a further 16-code descent.
        for d in 1 to 7 loop
          fell(k)(d)<='0';
          if tap(h,1,k-d)-h(1)(k)>=256 then fell(k)(d)<='1';end if;
        end loop;
        if fell(k)="0000000" then strong2(k)<='0';else strong2(k)<='1';end if;
        quiet4(k)<='0';
        if tap(h,4,k-3)> release_q and tap(h,4,k-2)> release_q and
           tap(h,4,k-1)> release_q and tap(h,4,k)> release_q then quiet4(k)<='1';end if;
        marks(k)<=passes(k) and ((not live) or recent or strong5(k));
      end loop;
      strong3<=strong2;strong4<=strong3;strong5<=strong4;
      quiet5<=quiet4;
      if restart='1' then passes<="0000";marks<="0000";end if;
    end if;
  end process;

  -- Store sums of eight admitted quartets. The tree is fully registered.
  -- Admission has a fixed two-quartet lookahead for vetoing the opening.
  process(clk)
  begin
    if rising_edge(clk) then
      ab<=h(6)(0)+h(6)(1);
      cd<=h(6)(2)+h(6)(3);
      block_sum<=ab+cd;
      for k in 0 to 3 loop
        bands(k)<='0';
        if h(7)(k)*32>=base-32*6*16 and h(7)(k)*32<=base+32*6*16 then
          bands(k)<='1';
        end if;
        q8(k)<=fifo(2*k)+fifo(2*k+1);
      end loop;
      q16(0)<=q8(0)+q8(1);
      q16(1)<=q8(2)+q8(3);
      base<=q16(0)+q16(1);
      warmed(1 to 3)<=warmed(0 to 2);
      if restart='1' then
        fifo<=(others=>0);count<=0;warmed<="0000";
        live<='0';recent<='0';recycled<='0';wait_count<=0;
      else
        if valid(8)='1' and live='0' and passes="0000" and wait_count=0
           and (recycled='0' or bands="1111") then
          fifo(1 to 7)<=fifo(0 to 6);
          fifo(0)<=block_sum;
          if count<8 then count<=count+1;end if;
          if count=7 then warmed(0)<='1';end if;
        end if;
        recent<='0';
        if wait_count>0 then wait_count<=wait_count-1;end if;
        if passes/="0000" then
          live<='1';
          recent<=not live;
        elsif quiet5/="0000" and live='1' then
          -- The release quartet contains the fourth quiet word.
          -- Seven further admission cycles skip the lookahead and tail.
          live<='0';recycled<='1';wait_count<=7;
        end if;
      end if;
    end if;
  end process;
  -- Confirm the earliest raw minimum in any eight-sample opening that
  -- includes it. All lanes compare concurrently, including across groups.
  lanes: for k in 0 to 3 generate
    signal earlier,later : bit_vector(1 to 7);
  begin
    rivals: for i in 1 to 7 generate
      earlier(i)<='1' when tap(h,age,k)<tap(h,age,k-i) else '0';
      later(i)<='1' when tap(h,age,k)<=tap(h,age,k+i) else '0';
    end generate;
    process(clk)
    begin
      if rising_edge(clk) then
        qualify(k)<='0';
        if around(k to k+7)/="00000000" then qualify(k)<='1';end if;
        win(k)<='0';
        if valid(age)='1' and h(age)(k)<threshold_q and
           earlier="1111111" and later="1111111" then
          win(k)<='1';
        end if;
      end if;
    end process;
  end generate;
  accept<=qualify and win;
  process(clk)
  begin
    if rising_edge(clk) then
      raw<=h(age);
      raw_tick<=ticks(age);
      hit<='0';
      height_valid<='0';
      for k in 0 to 3 loop
        if accept(k)='1' and restart='0' then
          hit<='1';
          -- First height at tick 22, even with deferred reset ending as
          -- late as tick 17. peakfinding queues this pulse during recovery.
          -- Do not move it into reset or shorten the warm-up without
          -- rerunning tests/sim_recycled/overlap.py on all four lanes.
          height_valid<='1';
          height_word<="01" & std_logic_vector(to_unsigned(k,2)) &
            std_logic_vector(raw_tick(27 downto 0)) & x"000" &
            std_logic_vector(raw_tick(31 downto 28)) & std_logic_vector(to_signed(raw(k),16));
        end if;
      end loop;

      -- The integral trails the height by two quartets. Register each
      -- reduction level, retaining the partial through the first minimum.
      integrate_tick<=ticks(age+2);
      a_valid<=valid(age+2);
      left<=pair(h(age+2)(0),h(age+2)(1));
      right<=pair(h(age+2)(2),h(age+2)(3));
      block_tick<=integrate_tick;
      b_valid<=a_valid;
      if left.val<=right.val then
        group_data<=(left.sum+right.sum,left.through,left.val);
      else
        group_data<=(left.sum+right.sum,left.sum+right.through,right.val);
      end if;
    end if;
  end process;

  -- Union of [peak group - 2, peak group + 8), clipped to the gate.
  -- Once input stops, let the tags and last complete frame drain.
  process(clk)
  begin
    if rising_edge(clk) then
      history(1)<=hit;
      history(2 to 9)<=history(1 to 8);
      area_valid<='0';
      if restart='1' then
        history<=(others=>'0');
        active<='0';
        running<=(others=>'0');
      elsif b_valid='1' and (hit='1' or history/="000000000") then
        if active='0' then first_tick<=block_tick;end if;
        running<=running+to_signed(group_data.sum,32);
        if active='0' or group_data.val<lowest then
          lowest<=group_data.val;
          min_tick<=block_tick;
          partial<=running+to_signed(group_data.through,32);
        end if;
        last_tick<=block_tick+1;
        active<='1';
      else
        if active='1' then
          -- The clipped boundary area appears at tick 28. The serializer
          -- queues its first beat at tick 29. Keep the reader tail bound
          -- in peakfinding in sync with changes to this final cut.
          area_valid<='1';
          area_frame<=x"1111" & std_logic_vector(to_signed(lowest,16)) &
            std_logic_vector(running) & std_logic_vector(partial) &
            std_logic_vector(min_tick) & std_logic_vector(first_tick) & std_logic_vector(last_tick);
        end if;
        running<=(others=>'0');
        active<='0';
      end if;
    end if;
  end process;
end architecture;
