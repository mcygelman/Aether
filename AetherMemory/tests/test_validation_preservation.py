"""Input-led preservation oracles for validation MF-T04 and MF-T08."""
import json

import pytest

from memory_fabric import FixedClock, MemoryEngine
from memory_fabric import history
from memory_fabric.cartridge import fingerprint
from memory_fabric.errors import MemoryFabricError

HISTORY_TABLES = ("config", "config_changes", "profiles", "notes", "tags", "links",
                  "reviews", "outcomes", "levels", "card", "review_responses",
                  "projects", "scaffolds", "guides", "teachframes", "threads",
                  "thread_elements", "dashboards", "dashboard_elements")


def canonical(rows):
    return sorted(json.dumps(dict(row), sort_keys=True, ensure_ascii=False) for row in rows)


def stored(engine, table):
    assert table in HISTORY_TABLES
    return canonical(engine.cart.conn.execute("SELECT * FROM " + table))


def test_all_read_surfaces_preserve_persisted_state(engine, clock):
    nid = engine.remember("Current route", "Use the north entrance", "lesson", ["route"])
    before, revision = fingerprint(engine.cart.conn), engine.revision
    tools = engine.tools()
    for _ in range(3):
        clock.advance(7)
        engine.note(nid)
        engine.recall(["route"])
        engine.discover("north")
        engine.maintain(action="inspect", id=nid)
        engine.maintain(action="history")
        engine.maintain(action="reconstruct", id=nid, at_revision=revision)
        engine.query("SELECT note_id,body FROM notes")
        engine.dashboard()
        engine.session_start(task_tags=["route"], working_context_tokens=8000)
        tools.dispatch("memory_preflight", {"ids": [nid]})
        tools.dispatch("memory_load", {"ids": [nid], "refresh": False})
        assert engine.revision == revision
        assert fingerprint(engine.cart.conn) == before


@pytest.mark.parametrize("reinforce", [False, True])
def test_duplicate_load_is_one_pull_and_only_selected_associations_change(engine, clock, reinforce):
    ids = [engine.remember(n, "body-" + n, "fact", [n]) for n in ("alpha", "beta", "unrelated")]
    a, b, c = ids
    engine.link(a, b, strength=0.4)
    engine.link(a, c, strength=0.6)
    engine.link(b, c, strength=0.5)
    notes_before = {r["note_id"]: dict(r) for r in engine.cart.conn.execute("SELECT * FROM notes")}
    links_before = {r["link_id"]: dict(r) for r in engine.cart.conn.execute("SELECT * FROM links")}
    clock.advance(4)
    returned = engine.load([a, a, b, b], reinforce_links=reinforce)
    assert [n["note_id"] for n in returned] == [a, b]
    for row in engine.cart.conn.execute("SELECT * FROM notes"):
        old, new = notes_before[row["note_id"]], dict(row)
        if row["note_id"] not in (a, b):
            assert old == new
        else:
            assert new["pull_count"] == old["pull_count"] + 1
            assert new["last_pulled_at"] == clock.now()
            changed = {k for k in old if old[k] != new[k]}
            assert changed <= {"refreshed_at", "switch_at", "pull_count", "last_pulled_at"}
    for row in engine.cart.conn.execute("SELECT * FROM links"):
        old, new = links_before[row["link_id"]], dict(row)
        if reinforce and {row["a"], row["b"]} == {a, b}:
            assert new["reinforce_count"] == old["reinforce_count"] + 1
            assert new["strength"] == pytest.approx(0.4 + engine.settings()["reinforce_delta"])
        else:
            assert old == new


def test_valid_then_invalid_load_batch_has_no_partial_refresh(engine, clock):
    nid = engine.remember("Selected", "must remain unchanged on refusal", "fact")
    clock.advance(8)
    before, revision = fingerprint(engine.cart.conn), engine.revision
    with pytest.raises(MemoryFabricError, match="unknown note"):
        engine.load([nid, "missing"])
    assert engine.revision == revision and fingerprint(engine.cart.conn) == before


@pytest.mark.parametrize("seed", [7, 19, 41])
def test_reconstruction_matches_independently_captured_revisions_after_reopen(tmp_path, seed):
    path = tmp_path / "history.sqlite"
    clock = FixedClock("2026-11-28T00:00:00Z")
    snapshots = {}

    def capture(e):
        snapshots[e.revision] = {t: stored(e, t) for t in HISTORY_TABLES}

    with MemoryEngine.create(str(path), "synthetic-owner", clock=clock, seed_resources=False) as e:
        e.bind_session("synthetic-owner", "validation-history")
        capture(e)
        a = e.remember("Original", f"exact body {seed}", "fact", ["old"], importance=0.7312345678901234)
        capture(e)
        b = e.remember("Evidence", f"source {seed}", "lesson", ["evidence"])
        capture(e)
        e.link(a, b, strength=0.6123456789012345)
        capture(e)

        def maintain(action, **kw):
            e.maintain(action=action, expected_revision=e.revision, reason="synthetic validation", **kw)
            capture(e)

        maintain("revise", id=a, body=f"corrected {seed}", title="Current", tags=["current"])
        maintain("organize", id=b, tags=["source", f"case-{seed}"])
        maintain("unlink", id=a, to_id=b)
        maintain("bury", id=b)
        maintain("raise", id=b)
        e.workspace("create", {"record_type": "projects", "note_id": a, "operation_id": "project"})
        capture(e)
        thread = e.workspace("create", {"record_type": "threads", "title": "Thread",
                                       "body": "Investigation", "operation_id": "thread"})["id"]
        capture(e)
        e.workspace("thread_edit", {"thread_id": thread, "note_id": b})
        capture(e)
        e.change_setting("surface_threshold", 0.35, reason="synthetic sensitivity")
        capture(e)
    with MemoryEngine.open(str(path), clock=clock, read_only=True) as e:
        assert e.open_report.sealed and not e.open_report.tampered
        before = fingerprint(e.cart.conn)
        for revision, expected in snapshots.items():
            reconstructed = history.reconstruct(e.cart, revision)
            assert set(reconstructed) == set(HISTORY_TABLES)
            assert {t: canonical(reconstructed[t]) for t in HISTORY_TABLES} == expected
        assert fingerprint(e.cart.conn) == before

