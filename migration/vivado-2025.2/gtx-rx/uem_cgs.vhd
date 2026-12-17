-- Both ADCs use the same 250 MHz clock. Cross the common bus reset once
-- so their training controllers always see the same reset edge.
library ieee;
use ieee.std_logic_1164.all;

entity uem_cgs_reset is
  port (core_clk, reset : in std_logic; reset_core : out std_logic);
end entity;

architecture rtl of uem_cgs_reset is
  signal pipe : std_logic_vector(1 downto 0) := "11";
  attribute ASYNC_REG : string;
  attribute ASYNC_REG of pipe : signal is "TRUE";
begin
  process (core_clk)
  begin
    if rising_edge(core_clk) then
      pipe <= pipe(0) & reset;
    end if;
  end process;
  reset_core <= pipe(1);
end architecture;

-- One controller per four-lane ADC. The ADC keeps sending K28.5 while
-- training is high (SYNC~ low), even after both GTX align enables drop.
library ieee;
use ieee.std_logic_1164.all;

entity uem_cgs is
  port (
    core_clk, bus_clk : in std_logic;
    reset, request, rx_ready : in std_logic;  -- bus domain, request held until busy
    reset_core : in std_logic;               -- shared in the ADC domain
    commas, clean, lane_busy, user_data : in std_logic_vector(3 downto 0);
    comma_enable, training : out std_logic;
    busy, data_valid : out std_logic           -- bus domain
  );
end entity;

architecture rtl of uem_cgs is
  constant settle_cycles : positive := 32;
  constant find_timeout : positive := 256;
  constant verify_timeout : positive := 64;
  constant ilas_timeout : positive := 1024;
  type state_t is (idle, find_k, settle, verify_k, retry, wait_ilas, streaming);
  signal state : state_t := idle;
  signal ticks : natural range 0 to ilas_timeout - 1 := 0;
  signal train, enable, active, valid : std_logic := '0';

  signal request_meta, start, ready_bus, ready_meta, ready : std_logic := '0';
  signal busy_meta, busy_bus, valid_meta, valid_bus : std_logic := '0';
  attribute ASYNC_REG : string;
  attribute ASYNC_REG of request_meta, start, ready_meta, ready,
                         busy_meta, busy_bus, valid_meta, valid_bus : signal is "TRUE";
begin
  training <= train;
  comma_enable <= enable;
  busy <= busy_bus;
  data_valid <= valid_bus and not busy_bus;

  -- The FMC register holds request until it observes busy. Do not drive
  -- the pin or make training decisions from asynchronous bus signals.
  process (core_clk)
  begin
    if rising_edge(core_clk) then
      request_meta <= request;
      start <= request_meta;
      ready_meta <= ready_bus;
      ready <= ready_meta;
    end if;
  end process;

  process (bus_clk)
  begin
    if rising_edge(bus_clk) then
      -- Register the reduction of lock, restart and four lane FSMs in
      -- their source domain before crossing to the faster core clock.
      ready_bus <= rx_ready;
      busy_meta <= active;
      busy_bus <= busy_meta;
      valid_meta <= valid;
      valid_bus <= valid_meta;
      if reset = '1' then
        busy_meta <= '0';
        busy_bus <= '0';
        valid_meta <= '0';
        valid_bus <= '0';
      end if;
    end if;
  end process;

  process (core_clk)
  begin
    if rising_edge(core_clk) then
      valid <= '0';
      if reset_core = '1' then
        state <= idle;
        train <= '0';
        enable <= '0';
        active <= '0';
        ticks <= 0;
      elsif (start = '1' and (state = idle or state = streaming)) or
            (state /= idle and ready /= '1') then
        -- A lost PHY after a request invalidates the entire four-lane link.
        state <= find_k;
        train <= '1';
        enable <= ready;
        active <= '1';
        ticks <= 0;
      else
        case state is
          when idle =>
            null;
          when find_k =>
            enable <= '1';
            -- A disparity pulse here is allowed. This is only a candidate
            -- boundary. None of these characters count towards verification.
            if enable = '0' then
              -- Readiness just returned. Count only clocks with alignment on.
              ticks <= 0;
            elsif commas = "1111" then
              enable <= '0';
              state <= settle;
              ticks <= 0;
            elsif ticks = find_timeout - 1 then
              enable <= '0';
              state <= retry;
              ticks <= 0;
            else
              ticks <= ticks + 1;
            end if;
          when settle =>
            -- Discard 32 whole samples AFTER disabling alignment. The
            -- following sample is the first one eligible to release SYNC~.
            if ticks = settle_cycles - 1 then
              ticks <= 0;
              state <= verify_k;
            else
              ticks <= ticks + 1;
            end if;
          when verify_k =>
            if clean = "1111" then
              train <= '0';
              state <= wait_ilas;
              ticks <= 0;
            elsif ticks = verify_timeout - 1 then
              state <= retry;
              ticks <= 0;
            else
              ticks <= ticks + 1;
            end if;
          when retry =>
            -- Never pulse SYNC~ high on a failed CGS attempt.
            enable <= '1';
            state <= find_k;
          when wait_ilas =>
            if lane_busy = "0000" then
              -- A sustained bus transaction can delay request clearing.
              -- Complete this handshake before accepting another one.
              if start = '0' then
                active <= '0';
                state <= streaming;
              end if;
            elsif ticks = ilas_timeout - 1 then
              train <= '1';
              state <= retry;
              ticks <= 0;
            else
              ticks <= ticks + 1;
            end if;
          when streaming =>
            if user_data = "1111" then
              valid <= '1';
            end if;
        end case;
      end if;
    end if;
  end process;
end architecture;
