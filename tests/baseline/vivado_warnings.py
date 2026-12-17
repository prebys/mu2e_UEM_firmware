#!/usr/bin/env python3
"""Inventory Vivado diagnostics from selected logs and compare two inventories."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re


DIAGNOSTIC = re.compile(r"^\s*(CRITICAL WARNING|WARNING|ERROR):\s*(?:\[([^\]]+)\]\s*)?(.*)")
PATH_TOKEN = re.compile(r"""\[(?:See )?<root>/[^\]]*\]|'<root>/[^']*'|"<root>/[^"]*"|<root>/[^\s'"\]]+""")
FIELDS = ("phase", "id", "message")


def root_pattern(roots):
    # Match directory boundaries and accept either separator in Windows log paths.
    prefixes = []
    for root in roots:
        root = root.replace("\\", "/").rstrip("/")
        if not root or root == ".":
            raise ValueError("supply a full build directory as --root")
        prefixes.append(re.escape(root).replace("/", r"[/\\]"))
    if prefixes:
        return re.compile(r"(?<![\w/\\])(?:" + "|".join(sorted(prefixes, key=len, reverse=True)) + r")[/\\]")


def inventory(logs, roots):
    prefix = root_pattern(roots)
    messages = {}
    sources = []
    seen = set()
    for spec in logs:
        phase, sep, filename = spec.partition("=")
        if not sep:
            phase, filename = "", spec
        path = Path(filename)
        stat = path.stat()
        identity = stat.st_dev, stat.st_ino
        if identity in seen:
            raise ValueError(f"duplicate log: {path}")
        seen.add(identity)
        sources.append({"phase": phase, "path": str(path)})
        with path.open(encoding="utf-8", errors="replace") as stream:
            for number, line in enumerate(stream, 1):
                match = DIAGNOSTIC.match(line)
                if not match:
                    continue
                severity, message_id, message = match.groups()
                if prefix:
                    message = prefix.sub("<root>/", message)
                    message = PATH_TOKEN.sub(lambda m: m[0].replace("\\", "/"), message)
                key = phase, message_id or "", message
                if key not in messages:
                    messages[key] = {"counts": Counter(), "first": {"log": str(path), "line": number}}
                messages[key]["counts"][severity] += 1
    rows = [dict(zip(FIELDS, key), **messages[key]) for key in sorted(messages)]
    return {"format": 1, "logs": sources, "messages": rows}


def load_rows(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["format"] != 1:
        raise ValueError(f"unsupported inventory format in {path}")
    return {tuple(row[f] for f in FIELDS): row["counts"] for row in data["messages"]}


def compare(before, after):
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key, {}), after.get(key, {})
        if old == new:
            continue
        if not old:
            change = "new"
        elif not new:
            change = "removed"
        elif old.keys() != new.keys():
            change = "severity changed"
        else:
            change = "count changed"
        yield dict(zip(FIELDS, key), change=change, before=old, after=new)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    scan = commands.add_parser("inventory", help="print a JSON inventory with first log locations")
    scan.add_argument("logs", nargs="+", metavar="[PHASE=]LOG")
    scan.add_argument("--root", action="append", default=[], help="build prefix in the original log")
    diff = commands.add_parser("diff", help="print a JSON list of added, removed and changed messages")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "inventory":
            result = inventory(args.logs, args.root)
        else:
            result = list(compare(load_rows(args.before), load_rows(args.after)))
        print(json.dumps(result, indent=2))
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    main()
