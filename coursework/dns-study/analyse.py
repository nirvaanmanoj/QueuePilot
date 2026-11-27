"""Summarise results.csv -> stats.json (stdlib only)."""
import csv
import json
import os
import statistics as st

HERE = os.path.dirname(os.path.abspath(__file__))


def pct(sorted_vals, p):
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


rows = list(csv.DictReader(open(os.path.join(HERE, "results.csv"))))
stats = {}
for test in ("warm", "cold"):
    stats[test] = {}
    for server in dict.fromkeys(r["server"] for r in rows):
        sel = [r for r in rows if r["test"] == test and r["server"] == server]
        vals = sorted(float(r["ms"]) for r in sel if r["ms"])
        lost = sum(1 for r in sel if not r["ms"])
        stats[test][server] = {
            "n": len(sel), "lost": lost,
            "min": min(vals), "mean": st.mean(vals), "median": st.median(vals),
            "p95": pct(vals, 95), "max": max(vals), "stdev": st.pstdev(vals),
            "values": vals,
            "statuses": {s: sum(1 for r in sel if r["status"] == s) for s in set(r["status"] for r in sel)},
        }

with open(os.path.join(HERE, "stats.json"), "w") as f:
    json.dump(stats, f, indent=1)

for test in stats:
    print(f"\n== {test.upper()} ==")
    print(f"{'server':18s} {'n':>4} {'lost':>4} {'min':>7} {'mean':>7} {'median':>7} {'p95':>7} {'max':>8} {'sd':>7}")
    for s, d in sorted(stats[test].items(), key=lambda kv: kv[1]["median"]):
        print(f"{s:18s} {d['n']:4d} {d['lost']:4d} {d['min']:7.1f} {d['mean']:7.1f} {d['median']:7.1f} "
              f"{d['p95']:7.1f} {d['max']:8.1f} {d['stdev']:7.1f}  {d['statuses']}")
