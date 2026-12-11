#!/usr/bin/env python3
"""Read or apply a Rigol DG832 JSON preset over USBTMC."""

import argparse
import sys
import json
import datetime
import math

VID = 0x1ab1
PID = 0x0643

# set to True if you wish this program to save a snapshot of final settings
save_new_snapshot = False

# ---------------- basic USBTMC helpers ----------------

def connect():
    import usbtmc

    inst = usbtmc.Instrument(VID, PID)
    inst.timeout = 2.0   # seconds
    return inst

def return_to_local_and_close(inst):
    try:
        if getattr(inst, "iface", None) is not None:
            # python-usbtmc's local() is unimplemented.
            reply = list(inst.device.ctrl_transfer(0xA1, 161, 0, inst.iface.bInterfaceNumber, 1))
            if reply != [0x01]:
                raise RuntimeError(f"USB488 GO_TO_LOCAL returned {reply}")
    finally:
        inst.close()

def ask(inst, cmd, strip=True):
    try:
        resp = inst.ask(cmd)
        return resp.strip() if strip else resp
    except Exception as e:
        return f"N/A ({type(e).__name__})"

def write(inst, cmd):
    try:
        inst.write(cmd)
    except Exception as exc:
        raise RuntimeError(f"{cmd}: {exc}") from exc

def check_scpi_error(inst):
    reply = inst.ask("SYST:ERR?").strip()
    if reply.split(",", 1)[0].strip() not in ("0", "+0"):
        raise RuntimeError(f"DG832 error queue: {reply}")

# ---------------- helpers for applying settings ----------------

def _float_or_none(value):
    """Convert string like '1.000000E+03' to float, but keep N/A etc. as None."""
    if value is None:
        return None
    s = str(value).strip()
    if s == "" or s.startswith("N/A"):
        return None
    number = float(s)
    if not math.isfinite(number):
        raise ValueError(f"Expected a finite number, got {s!r}")
    return number

def _scpi_bool(v):
    if isinstance(v, bool):
        return 'ON' if v else 'OFF'
    s = str(v).strip().upper()
    if s in ('ON', '1', 'TRUE'):
        return 'ON'
    if s in ('OFF', '0', 'FALSE'):
        return 'OFF'
    raise ValueError(f"Expected ON or OFF, got {v!r}")

def _norm_func(name):
    if not name:
        return None
    s = str(name).upper().strip()
    mapping = {
        'SIN': 'SIN', 'SINE': 'SIN', 'SINUSOID': 'SIN',
        'SQU': 'SQU', 'SQUARE': 'SQU',
        'RAMP': 'RAMP',
        'PULS': 'PULS', 'PULSE': 'PULS',
        'NOIS': 'NOIS', 'NOISE': 'NOIS',
        'DC': 'DC',
        'USER': 'USER', 'ARB': 'USER', 'ARBITRARY': 'USER',
    }
    return mapping.get(s, s)

def apply_channel_settings(inst, ch: int, settings: dict):
    """Apply a settings dict to channel ch.

    Expected keys (all optional):
      func, freq, volt, unit, offset, phase, high, low,
      output, load, square_duty, pulse_duty, pulse_width, rise, fall
    """
    if not settings:
        return

    P = lambda suffix: f"SOUR{ch}:{suffix}"
    O = lambda suffix="": f"OUTP{ch}{suffix}"

    s = {k.lower(): v for k, v in settings.items() if v is not None}
    output = s.get('output')
    if output == 'OFF':
        write(inst, O(" OFF"))
        if _scpi_bool(inst.ask(O("?"))) != "OFF":
            raise RuntimeError(f"CH{ch} output did not turn off")

    # The load setting affects how the generator interprets voltage levels.
    if 'load' in s:
        write(inst, O(f":LOAD {s['load']}"))

    if 'func' in s:
        write(inst, P(f"FUNC {s['func']}"))

    # Units (VPP/VRMS) before amplitude
    if 'unit' in s:
        unit = str(s['unit']).upper()
        if unit in ('VPP', 'VRMS'):
            write(inst, P(f"VOLT:UNIT {unit}"))

    # Core numeric settings
    if 'freq' in s:
        write(inst, P(f"FREQ {s['freq']}"))
    if 'volt' in s:
        write(inst, P(f"VOLT {s['volt']}"))
    if 'offset' in s:
        write(inst, P(f"VOLT:OFFS {s['offset']}"))
    if 'phase' in s:
        write(inst, P(f"PHAS {s['phase']}"))

    # High/Low levels
    if 'low' in s:
        write(inst, P(f"VOLT:LOW {s['low']}"))
    if 'high' in s:
        write(inst, P(f"VOLT:HIGH {s['high']}"))

    # Function-specific
    if 'square_duty' in s:
        write(inst, P(f"FUNC:SQU:DCYC {s['square_duty']}"))
    if 'pulse_width' in s:
        write(inst, P(f"PULS:WIDT {s['pulse_width']}"))
    elif 'pulse_duty' in s:
        write(inst, P(f"PULS:DCYC {s['pulse_duty']}"))
    if 'rise' in s:
        write(inst, P(f"PULS:TRAN:LEAD {s['rise']}"))
    if 'fall' in s:
        write(inst, P(f"PULS:TRAN:TRA {s['fall']}"))

    check_scpi_error(inst)
    if output == 'ON':
        write(inst, O(" ON"))
        check_scpi_error(inst)

# ---------------- mapping from saved JSON -> settings dict ----------------

def settings_from_dump(d: dict) -> dict:
    """Convert a channel dump (CH1/CH2 from JSON file) into a settings dict."""
    if not isinstance(d, dict):
        raise ValueError("Channel settings must be a JSON object")

    s = {}

    # func
    func = d.get("FUNC")
    if func and not str(func).startswith("N/A"):
        func = _norm_func(func)
        if not func or not func.isascii() or not func.isalnum():
            raise ValueError(f"Invalid waveform {func!r}")
        s['func'] = func

    for field, setting in (
        ("FREQ", "freq"),
        ("VOLT", "volt"),
        ("VOLT:OFFS", "offset"),
        ("PHAS", "phase"),
        ("VOLT:HIGH", "high"),
        ("VOLT:LOW", "low"),
    ):
        value = _float_or_none(d.get(field))
        if value is not None:
            s[setting] = value

    # units
    unit = d.get("VOLT:UNIT")
    if unit and not str(unit).startswith("N/A"):
        s['unit'] = unit

    # output ON/OFF
    outp = d.get("OUTP")
    if outp is not None and outp != "UNKNOWN" and not str(outp).startswith("N/A"):
        s['output'] = _scpi_bool(outp)

    # load
    load_raw = d.get("OUTP:LOAD")
    if load_raw is not None and not str(load_raw).startswith("N/A"):
        load = str(load_raw).strip().upper()
        if load in ("INF", "INFINITY", "HIGHZ"):
            s['load'] = "INF"
        elif load in ("MIN", "MINIMUM", "MAX", "MAXIMUM"):
            s['load'] = load
        else:
            ohms = _float_or_none(load)
            if ohms == 9.9e37:  # DG800 readback for HighZ
                s['load'] = "INF"
            elif ohms is not None and ohms.is_integer() and 1 <= ohms <= 10000:
                s['load'] = int(ohms)
            else:
                raise ValueError(f"Invalid load {load_raw!r}")

    if s.get('func') in (None, "SQU"):
        duty = _float_or_none(d.get("SQU:DCYC"))
        if duty is not None:
            s['square_duty'] = duty
    if s.get('func') in (None, "PULS"):
        for field, setting in (
            ("PULSE:WIDT", "pulse_width"),
            ("PULSE:DCYC", "pulse_duty"),
            ("PULSE:TRAN:LEAD", "rise"),
            ("PULSE:TRAN:TRA", "fall"),
        ):
            value = _float_or_none(d.get(field))
            if value is not None:
                s[setting] = value

    return s

# ---------------- querying current config ----------------

def query_channel(inst, ch: int) -> dict:
    P = lambda suffix: f"SOUR{ch}:{suffix}"
    O = lambda suffix="": f"OUTP{ch}{suffix}"

    data = {}
    data["APPL?"]      = ask(inst, P("APPL?"))
    data["FUNC"]       = ask(inst, P("FUNC?"))
    data["FREQ"]       = ask(inst, P("FREQ?"))
    data["VOLT"]       = ask(inst, P("VOLT?"))
    data["VOLT:UNIT"]  = ask(inst, P("VOLT:UNIT?"))
    data["VOLT:OFFS"]  = ask(inst, P("VOLT:OFFS?"))
    data["PHAS"]       = ask(inst, P("PHAS?"))
    data["VOLT:HIGH"]  = ask(inst, P("VOLT:HIGH?"))
    data["VOLT:LOW"]   = ask(inst, P("VOLT:LOW?"))

    # Output state – OUTP{ch}? returns ON/OFF on your unit
    raw_outp = ask(inst, f"OUTP{ch}?")
    data["OUTP_RAW"] = raw_outp
    try:
        data["OUTP"] = _scpi_bool(raw_outp)
    except ValueError:
        data["OUTP"] = "UNKNOWN"

    data["OUTP:LOAD"]  = ask(inst, O(":LOAD?"))

    func = _norm_func(data["FUNC"])
    for key, command, waveform in (
        ("PULSE:DCYC", "PULS:DCYC?", "PULS"),
        ("PULSE:WIDT", "PULS:WIDT?", "PULS"),
        ("PULSE:TRAN:LEAD", "PULS:TRAN:LEAD?", "PULS"),
        ("PULSE:TRAN:TRA", "PULS:TRAN:TRA?", "PULS"),
        ("SQU:DCYC", "FUNC:SQU:DCYC?", "SQU"),
    ):
        data[key] = ask(inst, P(command)) if func == waveform else "N/A (inactive waveform)"

    return data

# ---------------- main ----------------

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("preset", nargs="?", help="JSON snapshot or settings file to apply")
    parser.add_argument("--channel", type=int, choices=(1, 2), help="apply and read only this channel")
    args = parser.parse_args(argv)
    channels = (args.channel,) if args.channel else (1, 2)

    settings = {}
    if args.preset:
        try:
            with open(args.preset) as file:
                preset = json.load(file)
            if not isinstance(preset, dict):
                raise ValueError("Preset must be a JSON object")
            settings = {ch: settings_from_dump(preset.get(f"CH{ch}", {})) for ch in channels}
            if not any(settings.values()):
                raise ValueError("Preset has no settings for the selected channel(s)")
        except (OSError, ValueError) as exc:
            print(f"ERROR: Could not load {args.preset}: {exc}", file=sys.stderr)
            return 1

    try:
        inst = connect()
    except Exception as e:
        print(f"ERROR: Could not open USBTMC instrument {hex(VID)}:{hex(PID)}: {e}", file=sys.stderr)
        return 1

    local_restored = True
    try:
        info = {"*IDN?": inst.ask("*IDN?").strip()}
        for ch, channel_settings in settings.items():
            apply_channel_settings(inst, ch, channel_settings)
        for ch in channels:
            info[f"CH{ch}"] = query_channel(inst, ch)
    except Exception as exc:
        print(f"ERROR: DG832 operation failed: {exc}", file=sys.stderr)
        return 1
    finally:
        try:
            return_to_local_and_close(inst)
        except Exception as exc:
            local_restored = False
            print(f"ERROR: DG832 USB cleanup failed: {exc}", file=sys.stderr)

    # Print and save
    json_text = json.dumps(info, indent=2, sort_keys=False)
    print(json_text)

    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"dg832_config_{timestamp}.json"

    if save_new_snapshot:
        try:
            with open(filename, "w") as f:
                f.write(json_text)
            print(f"\nConfiguration saved to: {filename}")
        except OSError as e:
            print(f"\nWARNING: Could not save JSON to file {filename}: {e}", file=sys.stderr)

    return 0 if local_restored else 1

if __name__ == "__main__":
    sys.exit(main())

