"""
Whole-file sanity check for a price update, run before the update is committed.

Compares the new prices file with the current one and writes a Markdown review summary.
Status "ok" means the change looks routine; "hold" means it looks unusual and should be
reviewed carefully before merging (the workflow opens a draft pull request in that case).

Usage:  python sanity_gate.py OLD.json NEW.json [--md price_changes.md] [--github-output FILE]
"""
import argparse
import json
import os
import statistics
import sys

# Hold the update when any of these is true. Tuned against real Kroger runs (see tests/replay).
MAX_COUNT_DROP = 0.03        # entry count falls by more than 3%
MAX_MEDIAN_MOVE = 0.08       # median move among changed items exceeds 8% (only judged when 30+ items changed)
MIN_CHANGED_FOR_MEDIAN = 30
MAX_BIG_MOVER_SHARE = 0.10   # more than 10% of all items move by over 25%
BIG_MOVE = 0.25
HARD_RATIO = 2.0             # any single item more than 2x up, or under 0.5x
SWITCH_MOVE = 0.50           # a product switch that also moves the price over 50% holds the update
LIST_MOVE = 0.20             # items moving more than 20% are listed in the summary
MAX_ROWS = 100


def load(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("prices", data.get("items", []))
    return {e["name"]: e for e in data}


def compare(old, new):
    changed, unit_changed = [], []
    for name, n in new.items():
        o = old.get(name)
        if not o:
            continue
        if o.get("priceUnit") != n.get("priceUnit"):
            unit_changed.append((name, o, n))
            continue
        op, np_ = o.get("priceUsd"), n.get("priceUsd")
        if not op or np_ is None or op == np_:
            continue
        changed.append((name, op, np_, np_ / op - 1.0, n))
    removed = sorted(set(old) - set(new))
    added = sorted(set(new) - set(old))
    return changed, unit_changed, removed, added


def product_switches(old, new):
    """Items whose product name changed between the two files: (name, old product, new product, pct)."""
    out = []
    for name, n in new.items():
        o = old.get(name)
        if not o or not o.get("productName") or not n.get("productName"):
            continue
        if o["productName"].strip().lower() == n["productName"].strip().lower():
            continue
        op, np_ = o.get("priceUsd"), n.get("priceUsd")
        pct = (np_ / op - 1.0) if op and np_ is not None and o.get("priceUnit") == n.get("priceUnit") else 0.0
        out.append((name, o["productName"], n["productName"], op, np_, pct))
    return sorted(out, key=lambda t: -abs(t[5]))


def evaluate(old, new):
    changed, unit_changed, removed, added = compare(old, new)
    reasons = []
    if old and (len(old) - len(new)) / len(old) > MAX_COUNT_DROP:
        reasons.append(f"Entry count fell from {len(old)} to {len(new)} (over {MAX_COUNT_DROP:.0%})")
    if changed:
        med = statistics.median(abs(c[3]) for c in changed)
        if len(changed) >= MIN_CHANGED_FOR_MEDIAN and med > MAX_MEDIAN_MOVE:
            reasons.append(f"Median price move among changed items is {med:.0%} (limit {MAX_MEDIAN_MOVE:.0%})")
        big = sum(1 for c in changed if abs(c[3]) > BIG_MOVE)
        if new and big / len(new) > MAX_BIG_MOVER_SHARE:
            reasons.append(f"{big} items ({big / len(new):.0%}) moved over {BIG_MOVE:.0%} (limit {MAX_BIG_MOVER_SHARE:.0%})")
        extreme = [c for c in changed if c[2] / c[1] > HARD_RATIO or c[2] / c[1] < 1 / HARD_RATIO]
        if extreme:
            names = ", ".join(c[0] for c in extreme[:8])
            reasons.append(f"{len(extreme)} items moved more than {HARD_RATIO:g}x: {names}")
    return changed, unit_changed, removed, added, reasons


def summary_line(old, new, changed, reasons):
    big = sum(1 for c in changed if abs(c[3]) > 0.5)
    tag = "HOLD" if reasons else "ok"
    return f"{len(changed)} changed, {big} moved over 50%, {len(old)} to {len(new)} entries [{tag}]"


def write_md(path, old, new, changed, unit_changed, removed, added, reasons, switches=None, report=None):
    lines = ["## Price update review", ""]
    if reasons:
        lines += ["**HOLD: this update looks unusual. Review before merging.**", ""]
        lines += [f"- {r}" for r in reasons] + [""]
    else:
        lines += ["Routine update: no sanity limit was hit.", ""]
    lines += [f"- Entries: {len(old)} to {len(new)} ({len(added)} added, {len(removed)} removed)",
              f"- Changed prices: {len(changed)}", ""]
    report = report or {}
    review = report.get("needsManualPrice") or []
    if review:
        lines += [f"### Needs a manual price ({len(review)})", "",
                  "The saved product is gone and the only replacement costs much more. The old price was kept.",
                  "Enter a price by hand (manual_prices.json) or accept the replacement.", "",
                  "| Item | Old product | Old | Replacement | Replacement price |", "|---|---|---|---|---|"]
        for r in review[:MAX_ROWS]:
            lines.append(f"| {r['name']} | {r['oldProduct']} {r['oldSize']} | {r['oldPrice']} | "
                         f"{r['candidateProduct']} {r['candidateSize']} | {r['candidatePrice']} |")
        lines.append("")
    stale = report.get("keptStale") or []
    if stale:
        lines += [f"### Saved product not found, old price kept ({len(stale)})", "",
                  ", ".join(f"{r['name']} ({r['misses']})" for r in stale[:MAX_ROWS]), ""]
    if switches:
        lines += [f"### Product changed ({len(switches)})", "",
                  "A different product is now priced for these items. Check each one is a fair swap.", "",
                  "| Item | Old product | New product | Old | New | Change |", "|---|---|---|---|---|---|"]
        for name, op_, np_n, o_price, n_price, pct in switches[:MAX_ROWS]:
            lines.append(f"| {name} | {op_} | {np_n} | {o_price} | {n_price} | {pct:+.0%} |")
        lines.append("")
    movers = sorted((c for c in changed if abs(c[3]) > LIST_MOVE), key=lambda c: -abs(c[3]))
    if movers:
        lines += [f"### Moved over {LIST_MOVE:.0%} ({len(movers)})", "",
                  "| Item | Old | New | Change | Unit |", "|---|---|---|---|---|"]
        for name, op, np_, pct, n in movers[:MAX_ROWS]:
            lines.append(f"| {name} | {op:.2f} | {np_:.2f} | {pct:+.0%} | {n.get('priceUnit')} |")
        if len(movers) > MAX_ROWS:
            lines.append(f"| ... {len(movers) - MAX_ROWS} more | | | | |")
        lines.append("")
    if unit_changed:
        lines += [f"### Unit changed ({len(unit_changed)})", ""]
        lines += [f"- {n}: {o.get('priceUnit')} to {nw.get('priceUnit')}" for n, o, nw in unit_changed[:MAX_ROWS]] + [""]
    if removed:
        lines += [f"### Removed ({len(removed)})", "", ", ".join(removed[:MAX_ROWS]), ""]
    if added:
        lines += [f"### Added ({len(added)})", "", ", ".join(added[:MAX_ROWS]), ""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("old")
    ap.add_argument("new")
    ap.add_argument("--md", default="price_changes.md")
    ap.add_argument("--github-output")
    ap.add_argument("--report", help="rejected.json from the fetch step (adds manual-price and stale sections)")
    args = ap.parse_args()
    old, new = load(args.old), load(args.new)
    changed, unit_changed, removed, added, reasons = evaluate(old, new)
    switches = product_switches(old, new)
    swapped_big = [s_ for s_ in switches if abs(s_[5]) > SWITCH_MOVE]
    if swapped_big:
        reasons.append(f"{len(swapped_big)} items switched product and moved over {SWITCH_MOVE:.0%}: "
                       + ", ".join(s_[0] for s_ in swapped_big[:8]))
    report = None
    if args.report and os.path.exists(args.report):
        with open(args.report, encoding="utf-8") as f:
            report = json.load(f)
    write_md(args.md, old, new, changed, unit_changed, removed, added, reasons, switches, report)
    line = summary_line(old, new, changed, reasons)
    print(line)
    for r in reasons:
        print("  HOLD:", r)
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as f:
            f.write(f"status={'hold' if reasons else 'ok'}\n")
            f.write(f"summary={line}\n")
            f.write(f"changed={'true' if (changed or unit_changed or removed or added) else 'false'}\n")


if __name__ == "__main__":
    sys.exit(main())
