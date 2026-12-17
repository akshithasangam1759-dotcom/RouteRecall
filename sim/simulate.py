"""Replay a month of synthetic 108 calls and compare dispatch policies.

    python -m sim.simulate --days 30            # offline, fast (LocalMemory)
    python -m sim.simulate --days 30 --hindsight # same replay against real Hindsight (slower)

Policies:
  map_only   - nearest capable hospital by map ETA (what a dispatcher without memory does)
  routerecall - learned ranking from memory; every outcome is retained back into memory
Outputs docs/results.json, docs/learning_curve.png and docs/results.md
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
from collections import defaultdict

from app.learning import Knowledge
from app.memory.local_store import LocalMemory
from app.ranker import rank
from app.geo import HOSPITALS_BY_ID
from app.world import World, congestion, refusal


def run(days: int, seed: int, memory=None, per_day: float = 12.0) -> dict:
    world = World(seed)
    calls = world.calls(days, per_day)
    memory = memory or LocalMemory(None)
    rows = []
    for call in calls:
        oracle = world.oracle_best(call)
        base_choice = rank(call, None)[0].hospital_id
        k = Knowledge(memory.outcome_records(), call.ts)
        mem_choice = rank(call, k)[0].hospital_id
        # a "trap" call: the map's nearest pick hides a problem only experience reveals
        trap = refusal(base_choice, call.injury, call.ts)[0] >= 0.3 or congestion(HOSPITALS_BY_ID[base_choice].corridor, call.ts) >= 1.5
        base_out = world.resolve(call, base_choice)
        mem_out = world.resolve(call, mem_choice)
        memory.retain_outcome(mem_out)  # the copilot learns only from its own dispatches
        rows.append(
            {
                "call": call.id,
                "day": (call.ts - calls[0].ts.replace(hour=0, minute=0)).days,
                "band": call.band,
                "injury": call.injury,
                "map_only_min": base_out.time_to_care_min,
                "routerecall_min": mem_out.time_to_care_min,
                "map_only_refused": not base_out.accepted,
                "routerecall_refused": not mem_out.accepted,
                "oracle_min": round(oracle, 1),
                "differs": base_choice != mem_choice,
                "trap": trap,
            }
        )
    return summarise(rows)


def summarise(rows: list[dict]) -> dict:
    by_week = defaultdict(list)
    for r in rows:
        by_week[r["day"] // 7 + 1].append(r)

    def agg(rs):
        traps = [r for r in rs if r["trap"]] or [{"map_only_min": 0, "routerecall_min": 0}]
        return {
            "trap_calls": sum(r["trap"] for r in rs),
            "trap_map_only_avg_min": round(statistics.mean(r["map_only_min"] for r in traps), 1),
            "trap_routerecall_avg_min": round(statistics.mean(r["routerecall_min"] for r in traps), 1),
            "calls": len(rs),
            "map_only_avg_min": round(statistics.mean(r["map_only_min"] for r in rs), 1),
            "routerecall_avg_min": round(statistics.mean(r["routerecall_min"] for r in rs), 1),
            "map_only_refusals": sum(r["map_only_refused"] for r in rs),
            "routerecall_refusals": sum(r["routerecall_refused"] for r in rs),
            "different_choice": sum(r["differs"] for r in rs),
        }

    overall = agg(rows)
    overall["minutes_saved_total"] = round(sum(r["map_only_min"] - r["routerecall_min"] for r in rows), 0)
    return {"overall": overall, "weeks": {w: agg(rs) for w, rs in sorted(by_week.items())}, "rows": rows}


def plot(result: dict, path: str) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    weeks = sorted(result["weeks"])
    base = [result["weeks"][w]["trap_map_only_avg_min"] for w in weeks]
    mem = [result["weeks"][w]["trap_routerecall_avg_min"] for w in weeks]
    rb = [result["weeks"][w]["map_only_refusals"] for w in weeks]
    rm = [result["weeks"][w]["routerecall_refusals"] for w in weeks]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(11, 4.2))
    for ax in (a1, a2):
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", alpha=0.25)
    a1.plot(weeks, base, marker="o", color="#9aa0a6", lw=2.5, label="Map only (no memory)")
    a1.plot(weeks, mem, marker="o", color="#d93025", lw=2.5, label="RouteRecall (with memory)")
    a1.set_title("Minutes to admission on 'trap' calls\n(nearest hospital hides a refusal or jam)", loc="left", fontsize=11)
    a1.set_ylim(bottom=0)
    a1.set_xlabel("Week")
    a1.set_xticks(weeks)
    a1.legend(frameon=False)
    x = range(len(weeks))
    a2.bar([i - 0.2 for i in x], rb, width=0.4, color="#9aa0a6", label="Map only")
    a2.bar([i + 0.2 for i in x], rm, width=0.4, color="#d93025", label="RouteRecall")
    a2.set_xticks(list(x), [f"W{w}" for w in weeks])
    a2.set_title("Patients refused at the hospital door", loc="left", fontsize=11)
    a2.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(path, dpi=160)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--hindsight", action="store_true", help="retain into the configured Hindsight bank instead of local memory")
    ap.add_argument("--out", default="docs")
    args = ap.parse_args()
    memory = None
    if args.hindsight:
        from app.memory.factory import get_memory

        memory = get_memory()
    result = run(args.days, args.seed, memory)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "results.json"), "w") as f:
        json.dump({k: v for k, v in result.items() if k != "rows"}, f, indent=2)
    plot(result, os.path.join(args.out, "learning_curve.png"))
    o = result["overall"]
    lines = [
        "| Week | Calls | Trap calls | Trap calls: map only (min) | Trap calls: RouteRecall (min) | All calls: map only (min) | All calls: RouteRecall (min) | Refused: map only | Refused: RouteRecall |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for w, a in list(result["weeks"].items()) + [("**All**", o)]:
        lines.append(
            f"| {w} | {a['calls']} | {a['trap_calls']} | {a['trap_map_only_avg_min']} | {a['trap_routerecall_avg_min']} | "
            f"{a['map_only_avg_min']} | {a['routerecall_avg_min']} | {a['map_only_refusals']} | {a['routerecall_refusals']} |"
        )
    with open(os.path.join(args.out, "results.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\nTotal minutes saved over {o['calls']} calls: {o['minutes_saved_total']:.0f}")


if __name__ == "__main__":
    main()
