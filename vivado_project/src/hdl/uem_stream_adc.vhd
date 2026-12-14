library ieee;
use ieee.std_logic_1164.all;

entity uem_stream_adc is
  port (
    clk, gate_reset, stream_requested, gate_accept, gate_busy : in std_logic;
    admission_enable, stream_active_adc : out std_logic
  );
end entity;

architecture rtl of uem_stream_adc is
  type gate_state_t is (Idle, AwaitHandoff, AwaitCompletion);
  signal state : gate_state_t := Idle;
  signal request_sync : std_logic_vector(1 downto 0) := "00";
  signal active : std_logic := '0';
  attribute ASYNC_REG : string;
  attribute ASYNC_REG of request_sync : signal is "TRUE";
begin
  -- Stop new decisions when the synchronized request falls. Busy triggers
  -- still reach the normal rejection counter while the stream is enabled.
  admission_enable <= request_sync(1) and active and not gate_reset;
  stream_active_adc <= active;

  process (clk)
  begin
    if rising_edge(clk) then
      request_sync <= request_sync(0) & stream_requested;

      if gate_reset = '1' then
        -- Explicit recovery aborts the gate. Do not acknowledge a new start
        -- under reset or drop an existing acknowledgement for a held request.
        state <= Idle;
        active <= active and request_sync(1);
      elsif gate_accept = '1' then
        -- Also covers acceptance on the first idle edge after an earlier
        -- event, or on the edge that shifts a stop into request_sync(1).
        state <= AwaitHandoff;
        active <= '1';
      else
        case state is
          when Idle =>
            active <= request_sync(1);
          when AwaitHandoff =>
            -- During acquisition gate_busy is still low. Wait for the
            -- gate_done token to reserve the formatter before testing idle.
            if gate_busy = '1' then state <= AwaitCompletion; end if;
          when AwaitCompletion =>
            -- The handoff releases busy after the final strobe is consumed.
            if gate_busy = '0' then
              state <= Idle;
              active <= request_sync(1);
            end if;
        end case;
      end if;
    end if;
  end process;
end architecture;
