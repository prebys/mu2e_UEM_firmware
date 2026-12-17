library ieee;
use ieee.std_logic_1164.all;

entity uem_counter_snapshot is
  generic (width : positive);
  port (
    source_clk, bus_clk : in std_logic;
    request : in std_logic;
    counts : in std_logic_vector(width - 1 downto 0);
    ready : out std_logic;
    sample : out std_logic_vector(width - 1 downto 0)
  );
end entity;

architecture rtl of uem_counter_snapshot is
  signal request_sync : std_logic_vector(1 downto 0) := "00";
  signal captured : std_logic_vector(width - 1 downto 0) := (others => '0');
  signal captured_tag : std_logic := '0';
  signal tag_sync : std_logic_vector(2 downto 0) := "000";
  signal data_meta, data_sync : std_logic_vector(width - 1 downto 0) := (others => '0');
  attribute ASYNC_REG : string;
  attribute ASYNC_REG of request_sync, tag_sync, data_meta, data_sync : signal is "TRUE";
begin
  process (source_clk)
  begin
    if rising_edge(source_clk) then
      request_sync <= request_sync(0) & request;
      if request_sync(1) /= captured_tag then
        captured <= counts;
        captured_tag <= request_sync(1);
      end if;
    end if;
  end process;

  process (bus_clk)
  begin
    if rising_edge(bus_clk) then
      data_meta <= captured;
      data_sync <= data_meta;
      tag_sync <= tag_sync(1 downto 0) & captured_tag;
    end if;
  end process;

  -- The captured word is held until the next request. The tag takes an extra
  -- bus cycle, then the bus process latches the word on the following edge.
  ready <= '1' when tag_sync(2) = request else '0';
  sample <= data_sync;
end architecture;

library ieee;
use ieee.std_logic_1164.all;

entity uem_gate_handoff is
  port (
    trigger_clk, readout_clk : in std_logic;
    reset, gate_done, event_finished : in std_logic;
    gate_busy, gate_reset, readout_reset, readout_request : out std_logic
  );
end entity;

architecture rtl of uem_gate_handoff is
  signal trigger_catch, readout_catch : std_logic := '1';
  signal trigger_rst, readout_rst : std_logic_vector(1 downto 0) := "11";
  signal request_token, ack_token : std_logic := '0';
  signal req_sync, ack_sync, readout_ready_sync : std_logic_vector(1 downto 0) := "00";
  attribute ASYNC_REG : string;
  attribute ASYNC_REG of trigger_catch, readout_catch : signal is "TRUE";
  attribute ASYNC_REG of trigger_rst, readout_rst, req_sync, ack_sync, readout_ready_sync : signal is "TRUE";
begin
  -- Keep asynchronous assertion at the two pulse catchers. Recovery
  -- requires running ADC and GMII clocks for the token exchange. No
  -- state machine, strobe or abort logic consumes a catcher directly.
  process (trigger_clk, reset)
  begin
    if reset = '1' then
      trigger_catch <= '1';
    elsif rising_edge(trigger_clk) then
      trigger_catch <= '0';
    end if;
  end process;

  process (readout_clk, reset)
  begin
    if reset = '1' then
      readout_catch <= '1';
    elsif rising_edge(readout_clk) then
      readout_catch <= '0';
    end if;
  end process;

  -- Synchronize both edges before distributing reset. In particular the
  -- formatter and its cancellation edge detector must see one assertion
  -- on the same readout clock, even if the CSR changes near that clock.
  process (trigger_clk)
  begin
    if rising_edge(trigger_clk) then
      trigger_rst <= trigger_rst(0) & trigger_catch;
    end if;
  end process;

  process (readout_clk)
  begin
    if rising_edge(readout_clk) then
      readout_rst <= readout_rst(0) & readout_catch;
    end if;
  end process;

  process (trigger_clk)
  begin
    if rising_edge(trigger_clk) then
      if trigger_rst(1) = '1' then
        request_token <= '0';
        ack_sync <= "00";
        readout_ready_sync <= "00";
      else
        ack_sync <= ack_sync(0) & ack_token;
        readout_ready_sync <= readout_ready_sync(0) & not readout_rst(1);
        if gate_done = '1' and readout_ready_sync(1) = '1' then
          request_token <= not request_token;
        end if;
      end if;
    end if;
  end process;

  process (readout_clk)
  begin
    if rising_edge(readout_clk) then
      if readout_rst(1) = '1' then
        req_sync <= "00";
        ack_token <= '0';
      else
        req_sync <= req_sync(0) & request_token;
        if event_finished = '1' then
          ack_token <= req_sync(1);
        end if;
      end if;
    end if;
  end process;

  gate_reset <= trigger_rst(1);
  readout_reset <= readout_rst(1);
  gate_busy <= trigger_rst(1) or not readout_ready_sync(1) or (request_token xor ack_sync(1));
  -- On the cycle that consumes the final strobe, the formatter is already idle.
  -- Suppress the old request for that edge while ack_token catches up.
  readout_request <= (req_sync(1) xor ack_token) and not event_finished;
end architecture;
