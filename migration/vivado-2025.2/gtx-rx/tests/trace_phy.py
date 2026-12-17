"""Expose unused Wizard outputs in a private XSim copy of the VHDL wrapper."""
import sys
from pathlib import Path

source = Path(sys.argv[1]).read_text()


def insert(anchor, text):
    global source
    if source.count(anchor) != 1:
        raise SystemExit(f"Expected one instance of {anchor!r}")
    source = source.replace(anchor, text + anchor)


insert("  signal pll_reset,", """
  signal aligned, realign, comma, resetdone : std_logic_vector(3 downto 0);
  signal buf : std_logic_vector(11 downto 0);
""")
for i in range(4):
    insert(f"      gt{i}_rx_fsm_reset_done_out", f"""
      gt{i}_rxbyteisaligned_out => aligned({i}),
      gt{i}_rxbyterealign_out => realign({i}),
      gt{i}_rxcommadet_out => comma({i}),
      gt{i}_rxresetdone_out => resetdone({i}),
      gt{i}_rxbufstatus_out => buf({3*i+2} downto {3*i}),
""")


def field(name):
    return " & ".join(f"gt{i}_rx{name}" for i in reversed(range(4)))


insert("  tx_reset_done <=", f"""
  -- Each hex field has lane 0 at the right. Times in ps, sampled mid-cycle.
  monitor : process(rx_core_clk)
  begin
    if falling_edge(rx_core_clk) and now >= 16 us then
      report "TRACE " & integer'image(now / 1 ps) & " "
        & to_hstring(lock_sync & all_ready & restart & rxencommaalign) & " "
        & to_hstring(resetdone) & " " & to_hstring(aligned) & " "
        & to_hstring(realign) & " " & to_hstring(comma) & " " & to_hstring(buf) & " "
        & to_hstring({field('disperr')}) & " " & to_hstring({field('notintable')}) & " "
        & to_hstring({field('charisk')}) & " " & to_hstring({field('data')});
    end if;
  end process;
""")
print(source)
