"""Replay a fixed-clock Memory Fabric example, entirely in memory."""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parents[1] / "AetherMemory"))
from memory_fabric import FixedClock, MemoryEngine
from memory_fabric.cartridge import fingerprint
from memory_fabric.clock import add_days


def example(link_days):
    clock = FixedClock("2026-01-01T00:00:00Z")
    start = clock.now()
    agent = MemoryEngine.create(":memory:", "synthetic-demo", clock=clock, seed_resources=False)
    agent.remember("Test the rollback plan.", "Before a deployment, test the rollback plan.",
                   "standing_lesson", ["deployment"], note_id="lesson")
    agent.remember("Atlas runs on Server 7.", "Project Atlas runs on Server 7.",
                   "project_fact", ["atlas"], switch_in_days=90, note_id="server")
    agent.link("lesson", "server", "context", switch_at=add_days(start, link_days))
    return agent, clock, start


def replay(link_days):
    agent, clock, start = example(link_days)
    with agent:
        db = agent.cart.conn
        before = fingerprint(db), agent.revision
        results = {}
        for day in (1, 30):
            clock.set(add_days(start, day - 1))
            agent.cart.sync_clock()
            notes = {key: round(value, 5) for key, value in db.execute(
                "SELECT note_id, strength FROM temp.note_state ORDER BY note_id")}
            strength = db.execute("SELECT strength FROM temp.link_state").fetchone()[0]
            row = {"strength": notes, "link_strength": round(strength, 5), "recall": {}}
            for tag in ("deployment", "atlas"):
                preview = agent.recall([tag], max_headers=5, budget_tokens=600)
                if preview.more_available or (fingerprint(db), agent.revision) != before:
                    raise RuntimeError("Incomplete preview or unexpected write")
                row["recall"][tag] = [h.note_id for h in preview.headers]
            results[str(day)] = row
        if (agent.note("server")["body"] != "Project Atlas runs on Server 7." or
                agent.note("lesson")["body"] != "Before a deployment, test the rollback plan."):
            raise RuntimeError("The underlying notes changed")
        return results


def reinforcement():
    # Separate fixture so loading cannot change the two aging runs.
    agent, _, _ = example(7)
    with agent:
        def weight():
            return round(agent.cart.conn.execute("SELECT strength FROM links").fetchone()[0], 5)
        result = {"initial": weight()}
        headers = agent.recall(["deployment"]).headers
        result["after_preview"] = weight()
        agent.load([h.note_id for h in headers])
        result["after_loading_both"] = weight()
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare all results with the saved example")
    args = parser.parse_args()
    result = {"day_one_offset": 0, "link_switch_after_7_days": replay(7),
              "control_link_switch_after_90_days": replay(90), "reinforcement": reinforcement()}
    print(json.dumps(result, indent=2))
    if args.check and result != json.loads((HERE / "demo-results.json").read_bytes()):
        raise SystemExit("Replay differs from demo-results.json")


if __name__ == "__main__":
    main()
