--------------------------------------------------------------------------------
--
-- Company:
-- Engineer:       Matthew Jones - Purdue University
-- 
-- Create Date:    20:40:38 09/30/2016 
-- Design Name:    amc502
-- Module Name:    adc_trigger - RTL
-- Project Name:   AMC502 firmware
-- Target Devices: xc7k420tffv1156-1
-- Tool versions:  Vivado 2016.1
-- Description:    Forms trigger algorithms with primitive inputs
--
-- Dependencies:
--
-- Revision: 
-- Revision 0.01 - File Created
-- Additional Comments: 
--
--------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity adc_trigger is
  -- Nonzero seeds let the counter regression exercise a full 32-bit carry.
  generic (
    initial_admitted : unsigned(31 downto 0) := (others => '0');
    initial_rejected : unsigned(31 downto 0) := (others => '0')
  );
  port (
    clk : in std_logic;
    adc_fd : in std_logic_vector(3 downto 0);
    ext_trig : in std_logic;
    mask : in std_logic_vector(7 downto 0);
    pres : in std_logic_vector(15 downto 0);
    delay : in std_logic_vector(31 downto 0);
    trig : out std_logic;
    wrdata : out std_logic;
    wrdata_raw : out std_logic;
    outrst : out std_logic;
    ibusy : in std_logic;
    outevn_number : out std_logic_vector(31 downto 0);
    algorithm : out std_logic_vector(7 downto 0);
    trigger_counter_out : out unsigned(3 downto 0);
    recognized_count : out unsigned(31 downto 0) := (others => '0');
    admitted_count : out unsigned(31 downto 0) := (others => '0');
    gate_reset : in std_logic := '0';
    gate_accept : out std_logic := '0';
    rejected_count : out unsigned(31 downto 0) := (others => '0');
    ext_trig_card1 : in std_logic := '0';
    ext_select : in std_logic := '0';
    selected_ext_level : out std_logic := '0';
    admission_enable : in std_logic := '1'
  );
end adc_trigger;

architecture RTL of adc_trigger is
  type trigger_lookup_t is array(0 to 15) of std_logic_vector(7 downto 0);
  constant trigger_lookup : trigger_lookup_t := (
    "00000000",   -- 0000
    "00000001",   -- 0001
    "00000001",   -- 0010
    "00000011",   -- 0011
    "00000001",   -- 0100
    "00000011",   -- 0101
    "00000011",   -- 0110
    "01010111",   -- 0111
    "00000001",   -- 1000
    "00100011",   -- 1001
    "00000011",   -- 1010
    "00100111",   -- 1011
    "00000011",   -- 1100
    "00100111",   -- 1101
    "10000111",   -- 1110
    "00001111"    -- 1111
  );

  signal fmc0_sync, fmc1_sync, select_sync : std_logic_vector(1 downto 0) := "00";
  signal fd_meta, fd_sync : std_logic_vector(3 downto 0) := (others => '0');
  signal mask_meta, mask_sync : std_logic_vector(7 downto 0) := (others => '1');
  attribute ASYNC_REG : string;
  attribute ASYNC_REG of fmc0_sync, fmc1_sync, select_sync : signal is "TRUE";
  attribute ASYNC_REG of fd_meta, fd_sync, mask_meta, mask_sync : signal is "TRUE";

  signal input_valid : std_logic_vector(1 downto 0) := "00";
  signal last_mask : std_logic_vector(7 downto 0) := (others => '1');
  signal last_select, armed, trig_out : std_logic := '0';
  signal trigger_counter : unsigned(31 downto 0) := initial_admitted + initial_rejected;
  signal admission_counter : unsigned(31 downto 0) := initial_admitted;
  signal rejection_counter : unsigned(31 downto 0) := initial_rejected;
  signal decision, accepting : std_logic;

  constant data_raw_count : integer := 1024;
  signal counter_raw : integer range 0 to data_raw_count - 1;
  signal delay_count : unsigned(31 downto 0);
  signal evn_number : unsigned(31 downto 0) := initial_admitted;
  type delay_state_t is (Idle, WaitReset0, WaitReset1, Counting1, Counting2, Trigger);
  signal delay_state : delay_state_t := Idle;
begin
  -- Synchronize each jack before selection. Stage one feeds only stage two.
  -- A level input needs a sampled high and a sampled low to rearm. At the
  -- nominal 4 ns clock the 50 and 500 ns bench pulses span many samples.
  process (clk)
    variable alg : std_logic_vector(7 downto 0);
    variable external : std_logic;
  begin
    if rising_edge(clk) then
      fmc0_sync <= fmc0_sync(0) & ext_trig;
      fmc1_sync <= fmc1_sync(0) & ext_trig_card1;
      select_sync <= select_sync(0) & ext_select;
      fd_meta <= adc_fd;
      fd_sync <= fd_meta;
      mask_meta <= mask;
      mask_sync <= mask_meta;

      if select_sync(1) = '1' then
        external := fmc1_sync(1);
      else
        external := fmc0_sync(1);
      end if;
      selected_ext_level <= external;
      -- A set mask bit disables the corresponding source. Fast detect pins
      -- are independent levels, with the original coincidence table.
      alg := trigger_lookup(to_integer(unsigned(fd_sync))) and not mask_sync;
      alg(7) := external and not mask_sync(7);

      last_select <= select_sync(1);
      last_mask <= mask_sync;
      input_valid <= input_valid(0) & '1';
      trig_out <= '0';
      if gate_reset = '1' then
        input_valid <= "00";
        armed <= '0';
        algorithm <= (others => '0');
      elsif admission_enable /= '1' then
        -- Require a low sampled after re-enable. A level already high
        -- while disabled must not rearm on old lows in the synchronizer.
        input_valid <= "00";
        armed <= '0';
      elsif input_valid(1) = '0' or last_mask /= mask_sync or
            last_select /= select_sync(1) or mask_sync = x"ff" then
        -- Changing source or unmasking a high level is not an input edge.
        armed <= '0';
      elsif alg = x"00" then
        armed <= '1';
      else
        trig_out <= armed;
        if armed = '1' then
          algorithm <= alg;
        end if;
        armed <= '0';
      end if;
    end if;
  end process;

  trigger_counter_out <= trigger_counter(3 downto 0);
  recognized_count <= trigger_counter;
  admitted_count <= admission_counter;
  rejected_count <= rejection_counter;
  outevn_number <= std_logic_vector(evn_number);
  trig <= '1' when delay_state = Trigger else '0';
  decision <= trig_out and admission_enable and not gate_reset;
  accepting <= '1' when decision = '1' and delay_state = Idle and ibusy = '0' else '0';
  gate_accept <= accepting;

  -- A stop masks pending decisions and lets an accepted gate finish.
  -- Only explicit recovery reset aborts a gate. Counters are cumulative.
  process (clk)
  begin
    if rising_edge(clk) then
      if gate_reset = '1' then
        delay_state <= Idle;
        wrdata <= '0';
        wrdata_raw <= '0';
        outrst <= '0';
      else
        if decision = '1' then
          trigger_counter <= trigger_counter + 1;
          if accepting = '0' then
            rejection_counter <= rejection_counter + 1;
          end if;
        end if;

        case delay_state is
          when Idle =>
            wrdata <= '0';
            wrdata_raw <= '0';
            if accepting = '1' then
              admission_counter <= admission_counter + 1;
              if delay = x"00000000" then
                delay_state <= Trigger;
              else
                delay_count <= unsigned(delay);
                outrst <= '1';
                delay_state <= WaitReset0;
              end if;
            end if;

          when WaitReset0 =>
            outrst <= '1';
            delay_state <= WaitReset1;
            wrdata <= '0';
            counter_raw <= data_raw_count - 1;
            wrdata_raw <= '0';

          when WaitReset1 =>
            outrst <= '0';
            delay_state <= Counting1;
            wrdata <= '0';
            wrdata_raw <= '0';

          when Counting1 =>
            -- Both stages use the same delay timer. For a short gate leave
            -- this stage at zero before decrementing an unsigned zero.
            if counter_raw = 0 or delay_count = 0 then
              delay_state <= Counting2;
            else
              delay_count <= delay_count - 1;
              wrdata <= '1';
              counter_raw <= counter_raw - 1;
              wrdata_raw <= '1';
            end if;

          when Counting2 =>
            wrdata_raw <= '0';
            if delay_count = x"00000000" then
              delay_state <= Trigger;
            else
              delay_count <= delay_count - 1;
              wrdata <= '1';
            end if;

          when Trigger =>
            evn_number <= evn_number + 1;
            wrdata <= '0';
            delay_state <= Idle;
        end case;
      end if;
    end if;
  end process;
end RTL;
