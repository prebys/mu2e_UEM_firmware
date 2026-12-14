----------------------------------------------------------------------------------
-- Company:  UC Davis
-- Engineer: Nguyen Minh Truong
-- 
-- Create Date: 05/22/2019 08:43:39 PM
-- Design Name: 
-- Module Name: sumarea_module - Behavioral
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

library common;
use common.TextUtil.all;

entity sumarea_module is
  port (
    rst : in std_logic;
    clk_a : in std_logic;
    inwr : in std_logic;
    startplus : in std_logic;

    datain_org0 : in std_logic_vector(15 downto 0);
    datain_org1 : in std_logic_vector(15 downto 0);
    datain_org2 : in std_logic_vector(15 downto 0);
    datain_org3 : in std_logic_vector(15 downto 0);
    ithr : in std_logic_vector(31 downto 0);

    inbusy : in std_logic;
    clk_b : in std_logic;
    wrdata : out std_logic;
    outevent_number : out std_logic_vector(31 downto 0);
    sumpeak_out : out std_logic_vector(31 downto 0);

    orst : out std_logic;
    owr_peak_sum: out std_logic;
    dout_sum : out std_logic_vector(31 downto 0);

    owr_peak_height: out std_logic;
    dout_height : out std_logic_vector(63 downto 0);
    clear_fifo : in std_logic := '0'


  );
end sumarea_module;

architecture Behavioral of sumarea_module is

-- signal thr : std_logic_vector(15 downto 0) := x"F380"; --thr = -200
signal thr : std_logic_vector(15 downto 0) := x"B000";  -- 0xB000 = -20480
-- IMPORTANT: when passing in a threshold value through minicom, only assign up to 16 bits
--   For example, passing in 0xB000 would be fine, it will get passed in as 0x0000_B000, and 
--   the top 16 bits will be ignored. 
--   No extra logic is needed to convert the 32-bit value to 16 bits

signal datainsum : signed(31 downto 0) := (others => '0');
signal datasum0, datasum1, datasum2, datasum3 : signed(31 downto 0);
signal running_sum, full_area, partial_area, pending_partial : signed(31 downto 0);
signal area_minimum, pending_minimum : signed(15 downto 0);

subtype peak_tick_t is unsigned(31 downto 0);
signal wire_tick : peak_tick_t := to_unsigned(1, peak_tick_t'length);
signal maximum_tick, begin_tick, end_tick, pending_tick : peak_tick_t;
signal height_pending, area_has_height : std_logic := '0';

signal fifo_rst : std_logic := '0';
signal last_inwr : std_logic;

constant WINDOW_TOP_INDEX : integer := 19; -- 20 samples in the window

type sample_old_data_array is array (0 to WINDOW_TOP_INDEX - 4) of signed(15 downto 0);
type sample_new_input_array is array (0 to 3) of signed(15 downto 0);
type full_sample_array is array (0 to WINDOW_TOP_INDEX) of signed(15 downto 0);
type min_pipeline_array is array (0 to 4) of signed(15 downto 0); -- min pipeline for the four samples
type min_index_pipeline_array is array (0 to 4) of integer range 0 to 3; -- min index pipeline for the four samples


signal samples : sample_old_data_array;   -- latched values t-2 and t-1
signal inputs  : sample_new_input_array;  -- direct wires for t
signal samples_full : full_sample_array; -- all values (inc. direct wires) from t-2, t-1, and t

signal min_pipeline: min_pipeline_array; -- min pipeline for the four samples
signal min_index_pipeline : min_index_pipeline_array; -- min index pipeline for the four samples

signal peak_found : boolean := false;  -- flag to indicate if a peak was found

signal min_index : integer range 0 to 3 := 0;  -- index of the minimum value in the min_pipeline array
signal new_min : signed(15 downto 0) := to_signed(0, 16);  -- initialize to zero


signal comp01 : boolean;  -- comparison between min_pipeline(0) and min_pipeline(1)
signal comp02 : boolean;  -- comparison between min_pipeline(0) and min_pipeline(2)
signal comp03 : boolean;  -- comparison between min_pipeline(0) and min_pipeline(3)
signal comp04 : boolean;  -- comparison between min_pipeline(0) and min_pipeline(4)
signal comp12 : boolean;  -- comparison between min_pipeline(1) and min_pipeline(2)
signal comp13 : boolean;  -- comparison between min_pipeline(1) and min_pipeline(3)
signal comp14 : boolean;  -- comparison between min_pipeline(1) and min_pipeline(4)
signal comp23 : boolean;  -- comparison between min_pipeline(2) and min_pipeline(3)
signal comp24 : boolean;  -- comparison between min_pipeline(2) and min_pipeline(4)
signal comp34 : boolean;  -- comparison between min_pipeline(3) and min_pipeline(4)

signal comp_min_01 : boolean;  -- comparison between inputs(0) and inputs(1)
signal comp_min_02 : boolean;  -- comparison between inputs(0) and inputs(2)
signal comp_min_03 : boolean;  -- comparison between inputs(0) and inputs(3)
signal comp_min_12 : boolean;  -- comparison between inputs(1) and inputs(2)
signal comp_min_13 : boolean;  -- comparison between inputs(1) and inputs(3)
signal comp_min_23 : boolean;  -- comparison between inputs(2) and inputs(3)

  type sumstate_t is ( Idle,
                    WaitCount,
                    SendSum1,
                    InPulse,
                    SendStrobeCheck,
                    SendStrobe0,
                    SendStrobe1,
                    SendStrobe2,
                    SendStrobe3,
                    SendStrobe4,
                    SendStrobe5,
                    SendStrobe6
                     );
  signal sumstate : sumstate_t;

function all_above_threshold(v: full_sample_array; thr : signed(15 downto 0)) return boolean is 
begin
   -- Tells if all of the middle data points are "above" the threshold
   -- Remember, signals are negative, so "above" threshold means outside the threshold
   return (
      v(4) > thr and
      v(5) > thr and
      v(6) > thr and
      v(7) > thr
   );
end function;

begin

  datasum0 <= resize(samples_full(8), datasum0'length);
  datasum1 <= resize(samples_full(9), datasum1'length);
  datasum2 <= resize(samples_full(10), datasum2'length);
  datasum3 <= resize(samples_full(11), datasum3'length);

  orst <= fifo_rst;

   -- latch0 
   inputs(0) <= signed(datain_org0);  -- latch_datain_org0
   inputs(1) <= signed(datain_org1);  -- latch_datain_org1
   inputs(2) <= signed(datain_org2);  -- latch_datain_org2
   inputs(3) <= signed(datain_org3);  -- latch_datain_org3

  --  --  latch3         latch2     (these come from latches)
  --  samples_full(0) <= samples(0);  -- latch3_datain_org0  OLDEST (t=11)
  --  samples_full(1) <= samples(1);  -- latch3_datain_org1
  --  samples_full(2) <= samples(2);  -- latch3_datain_org2
  --  samples_full(3) <= samples(3);  -- latch3_datain_org3  ~old (t=8)

  --  --  latch2         latch1     (these come from latches)
  --  samples_full(4) <= samples(4);  -- latch2_datain_org0  mid-old (t=7)
  --  samples_full(5) <= samples(5);  -- latch2_datain_org1
  --  samples_full(6) <= samples(6);  -- latch2_datain_org2
  --  samples_full(7) <= samples(7);  -- latch2_datain_org3  mid-new (t=4)

  --  --  latch1         latch0      (these should all be instant wires)
  --  samples_full(8) <= inputs(0);  -- latch_datain_org0  ~new (t=3)
  --  samples_full(9) <= inputs(1);  -- latch_datain_org1
  --  samples_full(10) <= inputs(2); -- latch_datain_org2
  --  samples_full(11) <= inputs(3); -- latch_datain_org3  NEWEST (t=0)

  -- set samples_full(0 to 15) to samples(0 to 15)
  gen_samples : for i in 0 to WINDOW_TOP_INDEX - 4 generate  -- from 0 to 15
    samples_full(i) <= samples(i);
  end generate;

  -- set samples_full(16 to 19) to inputs(0 to 3)
  gen_inputs : for i in 0 to 3 generate
    samples_full(i + 16) <= inputs(i);
  end generate;

 -- SIGNAL PROCESSING
 process (clk_a) 
  variable current_min : signed(15 downto 0) := to_signed(0, 16);  -- initialize to zero
  
 begin
  if ( clk_a'event and clk_a = '1' ) then

    -- datainsum processing
    datainsum <= datasum0 + datasum1 + datasum2 + datasum3;
    last_inwr <= inwr;

    -- shift the samples down by 4
    -- samples(0) is the oldest sample (t=12 or 20 depending on the window size)
    -- newest samples will be added to top of array (highest indices) 
    
    -- set samples(0 to 11) <= samples(4 to 15) (assuming WINDOW_TOP_INDEX = 19)
    samples(0 to WINDOW_TOP_INDEX - 8) <= samples(4 to WINDOW_TOP_INDEX - 4);  
    -- then samples(12 to 15) <= inputs(0 to 3) (on a latch, so they come in next clock cycle)
    samples(WINDOW_TOP_INDEX - 8 + 1) <= inputs(0);  -- latch_datain_org0
    samples(WINDOW_TOP_INDEX - 8 + 2) <= inputs(1);  -- latch_datain_org1
    samples(WINDOW_TOP_INDEX - 8 + 3) <= inputs(2);  -- latch_datain_org2
    samples(WINDOW_TOP_INDEX - 8 + 4) <= inputs(3);  -- latch_datain_org3
    -- samples (16 to 19) will be directly wired to inputs(0 to 3) in the current clock cycle

    -- PROCESS MIN VALUES
    new_min <= inputs(0);  -- start with current_min equal to value of samples_full(0)

    -- find the minimum value in the current four inputs (inputs(0) to inputs(3))
    comp_min_01 <= (inputs(0) <= inputs(1));  -- comparison between inputs(0) and inputs(1)
    comp_min_02 <= (inputs(0) <= inputs(2));  -- comparison between inputs(0) and inputs(2)
    comp_min_03 <= (inputs(0) <= inputs(3));  -- comparison between inputs(0) and inputs(3)
    comp_min_12 <= (inputs(1) <= inputs(2));  -- comparison between inputs(1) and inputs(2)
    comp_min_13 <= (inputs(1) <= inputs(3));  -- comparison between inputs(1) and inputs(3)
    comp_min_23 <= (inputs(2) <= inputs(3));  -- comparison between inputs(2) and inputs(3)
    
    -- these comparisons will be used to find the minimum value in the current four inputs
    if (comp_min_01 and comp_min_02 and comp_min_03) then
      new_min <= inputs(0);  -- inputs(0) is the minimum value
      min_index <= 0;  -- index of the minimum value is 0
    elsif (not comp_min_01 and comp_min_12 and comp_min_13) then
      new_min <= inputs(1);  -- inputs(1) is the minimum value
      min_index <= 1;  -- index of the minimum value is 1
    elsif (not comp_min_01 and not comp_min_12 and comp_min_23) then
      new_min <= inputs(2);  -- inputs(2) is the minimum value
      min_index <= 2;  -- index of the minimum value is 2
    elsif (not comp_min_01 and not comp_min_12 and not comp_min_23) then
      new_min <= inputs(3);  -- inputs(3) is the minimum value
      min_index <= 3;  -- index of the minimum value is 3
    else
      new_min <= current_min;  -- if all comparisons fail, keep the current minimum
      min_index <= 0;  -- default index to 0
    end if;

    -- min_pipeline is array of five min values, one for each window
    min_pipeline(4) <= new_min;  -- min of samples_full(16 to 19)
    min_pipeline(3) <= min_pipeline(4); 
    min_pipeline(2) <= min_pipeline(3);
    min_pipeline(1) <= min_pipeline(2);
    min_pipeline(0) <= min_pipeline(1);
    -- 0 is oldest min, 4 is newest min, old entries are pushed to left

    -- pipeline for index of max in each sub-window
    min_index_pipeline(4) <= min_index;  -- index of min in samples_full(16 to 19)
    min_index_pipeline(3) <= min_index_pipeline(4);
    min_index_pipeline(2) <= min_index_pipeline(3);
    min_index_pipeline(1) <= min_index_pipeline(2);
    min_index_pipeline(0) <= min_index_pipeline(1);

    comp01 <= (min_pipeline(1) <= min_pipeline(2)); -- comparison between next clock's min_pipeline(0) and min_pipeline(1)
    comp02 <= (min_pipeline(1) <= min_pipeline(3)); -- comparison between next clock's min_pipeline(0) and min_pipeline(2)
    comp03 <= (min_pipeline(1) <= min_pipeline(4)); -- comparison between next clock's min_pipeline(0) and min_pipeline(3)
    comp04 <= (min_pipeline(1) <= current_min);     -- comparison between next clock's min_pipeline(0) and min_pipeline(4)
    comp12 <= (min_pipeline(2) <= min_pipeline(3)); -- comparison between next clock's min_pipeline(1) and min_pipeline(2)
    comp13 <= (min_pipeline(2) <= min_pipeline(4)); -- comparison between next clock's min_pipeline(1) and min_pipeline(3)
    comp14 <= (min_pipeline(2) <= current_min);     -- comparison between next clock's min_pipeline(1) and min_pipeline(3)
    comp23 <= (min_pipeline(3) <= min_pipeline(4)); -- comparison between next clock's min_pipeline(2) and min_pipeline(3)
    comp24 <= (min_pipeline(3) <= current_min);     -- comparison between next clock's min_pipeline(2) and min_pipeline(4)
    comp34 <= (min_pipeline(4) <= current_min);     -- comparison between next clock's min_pipeline(3) and min_pipeline(4)

  end if;

end process;

-- minimum calculation process
process (clk_a)
  variable min01234 : integer range 0 to 4;
  variable abs_min : signed(15 downto 0);

  variable min_in_center : boolean;


begin
  if (clk_a'event and clk_a = '1') then
        -- FIND ABS MIN VALUE (comparison tree)
    -- these integer values specify which window # the minimum value is in
    -- it will output the position of the left-most minimum among the five windows

    -- below code is compiled into an efficient priority encoder (hopefully)
    -- fpga should be able to calculate all the comparisons at once in parallel
    if (comp01 and comp02 and comp03 and comp04) then
      min01234 := 0;  -- min in window # 0 (oldest, leftmost)
    elsif (not comp01 and comp12 and comp13 and comp14) then
      min01234 := 1;  -- min in window # 1
    elsif (not comp01 and not comp12 and comp23 and comp24) then
      min01234 := 2;  -- min in window # 2
    elsif (not comp01 and not comp12 and not comp23 and comp34) then
      min01234 := 3;  -- min in window # 3
    else
      min01234 := 4;  -- min in window # 4 (newest, rightmost)
    end if;

    abs_min := min_pipeline(min01234); 

    min_in_center := (min01234 = 2);  -- if the minimum is in window #2

    peak_found <= (min_in_center and abs_min < signed(thr));
  end if;
end process;

  process (clk_a)
    variable next_sum : signed(31 downto 0);
    variable selected_sample : signed(15 downto 0);
  begin
    if rising_edge(clk_a) then
      owr_peak_height <= '0';
      owr_peak_sum <= '0';
      height_pending <= '0';
      -- Only this ADC register drives the asynchronous FIFO reset inputs.
      -- A zero gate has no first write. Carry its full clear pulse through
      -- this register, without delaying the ordinary first-write reset.
      fifo_rst <= clear_fifo;
      if rst = '1' then
        sumstate <= Idle;
        wire_tick <= to_unsigned(1, wire_tick'length);
        area_has_height <= '0';
        thr <= ithr(15 downto 0);
      else
        wire_tick <= wire_tick + 1;
        -- Keep the emitted height value, its tick and its partial sum together.
        -- The extra stage keeps the sample mux off the minimum comparison path.
        if height_pending = '1' and (area_has_height = '0' or pending_minimum < area_minimum) then
          area_minimum <= pending_minimum;
          maximum_tick <= pending_tick;
          partial_area <= pending_partial;
          area_has_height <= '1';
        end if;

        case sumstate is
          when Idle =>
            wire_tick <= to_unsigned(1, wire_tick'length);
            thr <= ithr(15 downto 0);
            if inwr = '1' and last_inwr = '0' then
              fifo_rst <= '1';
              sumstate <= WaitCount;
            end if;

          when WaitCount =>
            if wire_tick(2 downto 0) = 5 then
              wire_tick <= wire_tick;
              sumstate <= SendSum1;
            end if;

          when SendSum1 =>
            if inwr /= '1' then
              sumstate <= Idle;
            elsif samples_full(4) < signed(thr) and samples_full(5) < signed(thr) and
                  samples_full(6) < signed(thr) and samples_full(7) < signed(thr) then
              begin_tick <= wire_tick;
              running_sum <= datainsum;
              area_has_height <= '0';
              sumstate <= InPulse;
            end if;

          when InPulse =>
            -- datainsum belongs to samples_full(4..7) at this edge.
            if all_above_threshold(samples_full, signed(thr)) then
              next_sum := running_sum;
              full_area <= running_sum;
              end_tick <= wire_tick;
              sumstate <= SendStrobeCheck;
            else
              next_sum := running_sum + datainsum;
              running_sum <= next_sum;
            end if;

            if peak_found then
              selected_sample := samples_full(4 + min_index_pipeline(1));
              -- Format 2 keeps the first word and signed sample in place.
              -- Bits 19:16 of word two carry the upper four tick bits.
              dout_height <= "01" & std_logic_vector(to_unsigned(min_index_pipeline(1), 2)) &
                             std_logic_vector(wire_tick(27 downto 0)) &
                             x"000" & std_logic_vector(wire_tick(31 downto 28)) &
                             std_logic_vector(selected_sample);
              owr_peak_height <= '1';
              height_pending <= '1';
              pending_minimum <= selected_sample;
              pending_partial <= next_sum;
              pending_tick <= wire_tick;
            end if;

          when SendStrobeCheck =>
            if area_has_height = '1' or height_pending = '1' then
              sumstate <= SendStrobe0;
            else
              sumstate <= SendStrobe6;
            end if;

          when SendStrobe0 =>
            owr_peak_sum <= '1';
            dout_sum <= x"1111" & std_logic_vector(area_minimum);
            sumstate <= SendStrobe1;

          when SendStrobe1 =>
            owr_peak_sum <= '1';
            dout_sum <= std_logic_vector(full_area);
            sumstate <= SendStrobe2;

          when SendStrobe2 =>
            owr_peak_sum <= '1';
            dout_sum <= std_logic_vector(partial_area);
            sumstate <= SendStrobe3;

          when SendStrobe3 =>
            owr_peak_sum <= '1';
            dout_sum <= std_logic_vector(maximum_tick);
            sumstate <= SendStrobe4;

          when SendStrobe4 =>
            owr_peak_sum <= '1';
            dout_sum <= std_logic_vector(begin_tick);
            sumstate <= SendStrobe5;

          when SendStrobe5 =>
            owr_peak_sum <= '1';
            dout_sum <= std_logic_vector(end_tick);
            sumstate <= SendStrobe6;

          when SendStrobe6 =>
            if inwr = '1' then
              sumstate <= SendSum1;
            else
              sumstate <= Idle;
            end if;
        end case;
      end if;
    end if;
  end process;
end Behavioral;
