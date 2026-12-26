"""Writes docs/FEATURES.md and docs/ISSUES.md from the two json files beside them.

The json files are changed by hand, the tables never.
"""

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
STATUS = {"missing": "Missing", "partial": "Partial", "limited": "Works, with limits",
          "working": "Works, tested", "blocked": "Waits for somebody outside"}
SCALES = ("city", "near", "site", "plot", "building", "floor", "room", "all")


def problems(rows: list[dict]) -> list[str]:
    """A feature may not be called working without code, tests and a proof."""
    out = []
    root = HERE.parent
    numbers = {r["n"] for r in rows}
    for r in rows:
        if r["status"] not in STATUS or r["scale"] not in SCALES or not set(r["needs"]) <= numbers:
            out.append(f"{r['n']}: unknown status, scale or need")
        out += [f"{r['n']}: {f} is not there" for f in (*r["code"], *r["tests"])
                if not (root / f).exists()]
        if r["status"] != r["before"] and r["status"] in ("limited", "working") and not (
                r["code"] and r["tests"] and r["proof"]):
            out.append(f"{r['n']}: called {r['status']} without code, tests and proof")
    return out


def table(rows: list[dict]) -> str:
    count = Counter(r["status"] for r in rows)
    out = ["# The 67 features", "",
           "Made by `docs/features.py` from `docs/features.json`, the working list of both "
           "developers.", "",
           "| Status | Features |", "| --- | --- |",
           *(f"| {name} | {count[key]} |" for key, name in STATUS.items()), "",
           "“Works, tested” needs code, tests and a comparison with reference figures. "
           "“Works, with limits” names the limits. Stage: the order of work, 1 comes first; "
           "0 was there before.", ""]
    for group in dict.fromkeys(r["group"] for r in rows):
        out += [f"## {group}", "", "| | Feature | Status | Before | Owner | Stage | Needs "
                "| What is there, proof and limits |",
                "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for r in (r for r in rows if r["group"] == group):
            said = " ".join(t for t in (
                r["proof"] or r["today"] + ".", r["limits"] and f"Limits: {r['limits']}",
                r["review"] and f"For review by: {r['review']}.",
                r["outside"] and f"Needs from outside: {r['outside']}.") if t)
            out.append(f"| {r['n']} | {r['name']} | {STATUS[r['status']]} | {STATUS[r['before']]} "
                       f"| {r['owner'].title()} | {r['stage']} "
                       f"| {', '.join(map(str, r['needs']))} | {said} |")
        out.append("")
    return "\n".join(out)


def issues(rows: list[dict]) -> str:
    """Every confirmed bug and limit: who found it, where it stands, the test that holds it."""
    count = Counter(r["status"] for r in rows)
    out = ["# Issues", "", "Made by `docs/features.py` from `docs/issues.json`.", "",
           ", ".join(f"{n} {name}" for name, n in sorted(count.items())) + ".", "",
           "| | Status | Kind | Where | What | Found by | Owner | Test |",
           "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in sorted(rows, key=lambda r: r["status"] == "fixed"):
        cells = (r[k] for k in ("id", "status", "severity", "file", "what", "found_by", "owner",
                                "test"))
        out.append("| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    everything = json.loads((HERE / "features.json").read_text(encoding="utf-8"))
    wrong = problems(everything)
    print("\n".join(wrong) or "The list is in order.")
    (HERE / "FEATURES.md").write_text(table(everything), encoding="utf-8", newline="\n")
    sys.exit(bool(wrong))
    listed = json.loads((HERE / "issues.json").read_text(encoding="utf-8"))
    bare = [r["id"] for r in listed if r["status"] == "fixed" and not (
        HERE.parent / r["test"].split("::")[0]).is_file()]
    print("Fixed without a test:", ", ".join(bare) or "none")
    (HERE / "ISSUES.md").write_text(issues(listed), encoding="utf-8", newline="\n")
