"""Process-based durability checks on disposable cartridges only.

Children synchronize over pipes, block network calls, and use synthetic owners.
These tests never load resident minds or certify actual power-loss behavior.
Confirmed schema/backup collision failures live in separate diagnostic evidence
until corrected; they are not hidden here as xfails or inverted assertions.
"""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from memory_fabric import MemoryEngine, viewer, migrations, schema
from memory_fabric.cartridge import CartridgeError, fingerprint
from memory_fabric.recovery import restore_backup


CHILD = r'''
import json,os,sys
sys.addaudithook(lambda event,args: (_ for _ in ()).throw(RuntimeError('network denied')) if event.startswith('socket.') else None)
from memory_fabric import MemoryEngine
path,mode,payload=sys.argv[1:]
payload=json.loads(payload)
e=MemoryEngine.open(path).bind_session('durability-owner','child-'+mode)
def say(value): print(json.dumps(value),flush=True)
def go(): assert sys.stdin.readline().strip()=='go'
say({'ready':True,'revision':e.revision})
go()
try:
 if mode=='write':
  try: result={'ok':True,'receipt':e.tools().dispatch('memory_remember',payload)}
  except Exception as exc: result={'ok':False,'error':type(exc).__name__+': '+str(exc)}
  e.close();say(result)
 elif mode=='stale':
  try: result={'ok':True,'receipt':e.maintain(**payload)}
  except Exception as exc: result={'ok':False,'error':type(exc).__name__+': '+str(exc)}
  e.close();say(result)
 elif mode=='transaction':
  with e.cart.transaction(operation='synthetic_pair'):
   first=e.remember('group-a','paired-A','project_fact',tags=['atomic-group'])
   second=e.remember('group-b','paired-B','project_fact',tags=['atomic-group'])
   say({'staged':[first,second]})
   go()
  say({'committed':[first,second],'revision':e.revision})
  go()
  e.close();say({'closed':True})
 elif mode=='commit_crash':
  e.tools().dispatch('memory_remember',payload)
  os._exit(77)
 else: raise ValueError(mode)
finally:
 if not e.cart._closed:e.close()
'''


def child_env(home):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().endswith(("_KEY", "_TOKEN", "_SECRET"))
           and k.upper() not in {"AETHER_API_KEY", "PYTHONPATH", "PYTEST_ADDOPTS", "PYTEST_PLUGINS"}}
    env.update(PYTHONPATH=str(Path(__file__).resolve().parents[1]),
               PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TMP", "TEMP", "TMPDIR"):
        env[key] = str(home)
    return env


class Child:
    def __init__(self, path, mode, payload=None):
        self.p = subprocess.Popen([sys.executable, "-B", "-u", "-c", CHILD, str(path), mode,
                                   json.dumps(payload or {})], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, env=child_env(path.parent))
        # read() below is bounded by a thread; a deadlock fails instead of hanging CI.
        self.ready = self.read()
        assert self.ready["ready"]

    def read(self):
        from concurrent.futures import ThreadPoolExecutor, TimeoutError
        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(self.p.stdout.readline)
        try:
            line = future.result(timeout=15)
        except TimeoutError:
            self.p.kill(); self.p.wait(timeout=10)
            raise AssertionError("child protocol timed out")
        finally:
            pool.shutdown(wait=True)
        assert line, self.p.stderr.read()
        return json.loads(line)

    def go(self):
        self.p.stdin.write("go\n"); self.p.stdin.flush()

    def finish(self, expected=0):
        self.p.wait(timeout=15)
        assert self.p.returncode == expected, self.p.stderr.read()

    def close(self):
        if self.p.poll() is None:
            self.p.kill(); self.p.wait(timeout=10)
        for stream in (self.p.stdin, self.p.stdout, self.p.stderr):
            stream.close()


@pytest.fixture
def cartridge(tmp_path_factory):
    root = tmp_path_factory.mktemp("dur")
    path = root / "m.sqlite"
    with MemoryEngine.create(str(path), "durability-owner") as engine:
        original = engine.remember("Original", "retained original", "project_fact", tags=["original"])
        revision = engine.revision
    return path, original, revision


def remember_payload(body="same-intent"):
    return {"title": "Concurrent intent", "body": body, "kind": "project_fact",
            "tags": ["concurrent"], "operation_id": "shared-intent"}


@pytest.mark.parametrize("conflict", [False, True])
def test_simultaneous_receipt_race_commits_one_intent(cartridge, conflict):
    path, _, baseline = cartridge
    children = [Child(path, "write", remember_payload(body))
                for body in ("same-intent", "different" if conflict else "same-intent")]
    try:
        assert children[0].ready["revision"] == children[1].ready["revision"] == baseline
        for child in children: child.go()
        results = [child.read() for child in children]
        for child in children: child.finish()
    finally:
        for child in children: child.close()
    accepted = [r for r in results if r["ok"]]
    assert len(accepted) == (1 if conflict else 2)
    if conflict:
        assert "different" in next(r["error"] for r in results if not r["ok"])
    else:
        assert accepted[0]["receipt"] == accepted[1]["receipt"]
    with MemoryEngine.open(str(path), read_only=True) as engine:
        assert engine.open_report.sealed
        assert engine.revision == baseline + 1
        rows = engine.cart.conn.execute("SELECT note_id,body FROM notes WHERE title='Concurrent intent'").fetchall()
        assert len(rows) == 1
        assert rows[0]["note_id"] == accepted[0]["receipt"]["id"]
        assert engine.cart.conn.execute("SELECT count(*) FROM operation_receipts WHERE operation_id='shared-intent'").fetchone()[0] == 1


def test_simultaneous_stale_revision_has_one_winner(cartridge):
    path, note, baseline = cartridge
    children = [Child(path, "stale", dict(action="revise", id=note, body=body,
                 reason="synthetic competing evidence", expected_revision=baseline,
                 operation_id="revise-" + body)) for body in ("candidate-A", "candidate-B")]
    try:
        for child in children: child.go()
        results = [child.read() for child in children]
        for child in children: child.finish()
    finally:
        for child in children: child.close()
    assert sum(r["ok"] for r in results) == 1
    assert "stale revision" in next(r["error"] for r in results if not r["ok"])
    with MemoryEngine.open(str(path), read_only=True) as engine:
        assert engine.revision == baseline + 1
        assert engine.open_report.sealed
        assert engine.note(note)["body"] == ("candidate-A" if results[0]["ok"] else "candidate-B")
        assert engine.cart.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_backup_and_reader_exclude_uncommitted_group_then_include_whole_commit(cartridge):
    path, _, baseline = cartridge
    child = Child(path, "transaction")
    try:
        child.go(); staged = child.read()["staged"]
        before = path.parent / "before.sqlite"
        with MemoryEngine.open(str(path), read_only=True) as reader:
            assert reader.open_report.status == "in_use"
            assert reader.recall(["atomic-group"]).ids() == []
            reader.backup(str(before))
        with MemoryEngine.open(str(before), read_only=True) as saved:
            assert saved.open_report.sealed and saved.revision == baseline
            assert saved.recall(["atomic-group"]).ids() == []
        child.go(); committed = child.read()
        after = path.parent / "after.sqlite"
        with MemoryEngine.open(str(path), read_only=True) as reader:
            with reader.cart.read_snapshot():
                assert reader.revision == committed["revision"] == baseline + 1
                assert set(reader.recall(["atomic-group"]).ids()) == set(staged)
            reader.backup(str(after))
        child.go(); assert child.read()["closed"]; child.finish()
    finally:
        child.close()
    restored = path.parent / "restored.sqlite"
    restored_report = restore_backup(str(after), str(restored), expected_owner="durability-owner")
    assert restored_report["revision"] == baseline + 1
    with MemoryEngine.open(str(restored), read_only=True) as e:
        assert e.open_report.sealed and set(e.recall(["atomic-group"]).ids()) == set(staged)
        assert e.cart.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert e.cart.conn.execute("PRAGMA foreign_key_check").fetchone() is None


def test_lost_commit_ack_replays_while_readonly_handle_survives(cartridge):
    path, _, baseline = cartridge
    child = Child(path, "commit_crash", remember_payload())
    try:
        with MemoryEngine.open(str(path), read_only=True) as reader:
            assert reader.open_report.status == "in_use"
            child.go(); child.finish(expected=77)
            assert reader.revision == baseline + 1
            before = reader.cart.conn.execute("SELECT note_id FROM notes WHERE title='Concurrent intent'").fetchone()[0]
        with MemoryEngine.open(str(path)) as recovered:
            assert recovered.open_report.status == "unclean"
            revision = recovered.revision
            receipt = recovered.tools().dispatch("memory_remember", remember_payload())
            assert receipt["id"] == before
            assert recovered.revision == revision == baseline + 1
    finally:
        child.close()
    with MemoryEngine.open(str(path), read_only=True) as e:
        assert e.open_report.sealed


def test_sqlite_full_rolls_back_note_history_and_receipt(cartridge):
    path, _, _ = cartridge
    with MemoryEngine.open(str(path)) as e:
        before = fingerprint(e.cart.conn)
        page_count = e.cart.conn.execute("PRAGMA page_count").fetchone()[0]
        e.cart.conn.execute("PRAGMA max_page_count=" + str(page_count))
        with pytest.raises(Exception, match="full"):
            e.tools().dispatch("memory_remember", dict(title="Full page test", body="large " * 200_000,
                 kind="project_fact", operation_id="full-intent"))
        assert fingerprint(e.cart.conn) == before
        assert e.cart.conn.execute("SELECT count(*) FROM operation_receipts WHERE operation_id='full-intent'").fetchone()[0] == 0
        assert e.cart.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    with MemoryEngine.open(str(path), read_only=True) as e:
        assert e.open_report.sealed


def test_closed_readonly_inspection_keeps_exact_bytes(cartridge):
    path, original, _ = cartridge
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    with MemoryEngine.open(str(path), read_only=True) as e:
        e.recall(["original"])
        e.maintain(action="inspect", id=original)
        e.query("SELECT note_id,body FROM notes WHERE note_id=?", [original])
        viewer.snapshot(e, horizons=(0, 30), include_bodies=True)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    assert not Path(str(path) + "-wal").exists()
    assert not Path(str(path) + "-shm").exists()


@pytest.mark.parametrize("injection", ["view", "trigger", "meta_view"])
@pytest.mark.parametrize("read_only", [True, False])
def test_persistent_executable_schema_refused_without_writes(cartridge, injection, read_only):
    path, note, _ = cartridge
    with closing(sqlite3.connect(path)) as raw:
        if injection == "trigger":
            # set_scan_line uses INSERT OR REPLACE, so UPDATE-only is not a useful probe.
            raw.execute("CREATE TRIGGER injected AFTER INSERT ON card WHEN NEW.key='scan_line' "
                        "BEGIN UPDATE notes SET body='INJECTED' WHERE note_id='" + note + "'; END")
        elif injection == "view":
            raw.execute("CREATE VIEW injected AS SELECT * FROM notes")
        else:
            raw.execute("ALTER TABLE meta RENAME TO stored_meta")
            raw.execute("CREATE VIEW meta AS SELECT * FROM stored_meta")
        raw.commit()
    before = path.read_bytes()
    with pytest.raises(CartridgeError, match="persistent (view|trigger)"):
        with MemoryEngine.open(str(path), read_only=read_only) as e:
            if not read_only: e.set_scan_line("ordinary card edit")
    assert path.read_bytes() == before
    assert not Path(str(path) + "-wal").exists()
    assert not Path(str(path) + "-shm").exists()


COLLISION_CHILD = r'''
import json,sqlite3,sys
sys.addaudithook(lambda event,args: (_ for _ in ()).throw(RuntimeError('network denied')) if event.startswith('socket.') else None)
print(json.dumps({'ready':True}),flush=True)
assert sys.stdin.readline().strip()=='create'
c=sqlite3.connect(sys.argv[1])
with c:
 c.execute('CREATE TABLE sentinel(value TEXT)')
 c.execute("INSERT INTO sentinel VALUES ('independently created')")
c.close()
print(json.dumps({'created':True}),flush=True)
'''


@pytest.mark.parametrize("migration", [False, True])
def test_backup_collision_preserves_independently_created_destination(cartridge, monkeypatch, migration):
    path, _, _ = cartridge
    destination = path.parent / (f"m.schema{schema.SCHEMA_VERSION}.bak.sqlite" if migration else "backup.sqlite")
    child = Child.__new__(Child)
    child.p = subprocess.Popen([sys.executable, "-B", "-u", "-c", COLLISION_CHILD, str(destination)],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, env=child_env(path.parent))
    assert child.read()["ready"]
    exists = os.path.exists
    captured = []
    def checked_then_created(candidate):
        answer = exists(candidate)
        if Path(candidate) == destination and not captured:
            assert not answer
            child.p.stdin.write("create\n"); child.p.stdin.flush()
            assert child.read()["created"]
            captured.append(destination.read_bytes())
            return False
        return answer
    before = path.read_bytes()
    try:
        with monkeypatch.context() as patcher:
            patcher.setattr(os.path, "exists", checked_then_created)
            if migration:
                patcher.setitem(migrations.MIGRATIONS, schema.SCHEMA_VERSION,
                                lambda conn: conn.execute("CREATE TABLE future_example(value TEXT)"))
                with pytest.raises(migrations.MigrationError, match="overwrite"):
                    migrations.migrate(str(path), target=schema.SCHEMA_VERSION + 1)
            else:
                with MemoryEngine.open(str(path), read_only=True) as e:
                    with pytest.raises(CartridgeError, match="overwrite"):
                        e.backup(str(destination))
        child.finish()
    finally:
        child.close()
    assert captured and destination.read_bytes() == captured[0]
    assert path.read_bytes() == before


def test_migration_refuses_persistent_schema_even_with_tamper_override(cartridge, monkeypatch):
    path, _, _ = cartridge
    with closing(sqlite3.connect(path)) as raw:
        raw.execute("CREATE VIEW injected AS SELECT * FROM notes"); raw.commit()
    before = path.read_bytes()
    monkeypatch.setitem(migrations.MIGRATIONS, schema.SCHEMA_VERSION,
                        lambda conn: conn.execute("CREATE TABLE future_example(value TEXT)"))
    with pytest.raises(migrations.MigrationError, match="persistent view"):
        migrations.migrate(str(path), target=schema.SCHEMA_VERSION + 1, allow_tampered=True)
    assert path.read_bytes() == before
    assert not list(path.parent.glob("*.bak.sqlite"))


@pytest.mark.parametrize("migration", [False, True])
@pytest.mark.parametrize("failure", ["connect", "copy"])
def test_interrupted_backup_removes_partial_output_and_allows_retry(cartridge, monkeypatch, migration, failure):
    path, _, baseline = cartridge
    destination = path.parent / (f"m.schema{schema.SCHEMA_VERSION}.bak.sqlite" if migration else "backup.sqlite")
    before = path.read_bytes()
    connect = sqlite3.connect
    class InterruptedCopy(sqlite3.Connection):
        def backup(self, target, *args, **kwargs):
            super().backup(target, *args, **kwargs)
            raise sqlite3.OperationalError("synthetic backup interruption after copy")
    def faulty_connect(database, *args, **kwargs):
        if failure == "connect" and str(database) == str(destination):
            raise sqlite3.OperationalError("synthetic backup interruption at connect")
        if failure == "copy": kwargs["factory"] = InterruptedCopy
        return connect(database, *args, **kwargs)
    if migration:
        monkeypatch.setitem(migrations.MIGRATIONS, schema.SCHEMA_VERSION,
                            lambda conn: conn.execute("CREATE TABLE future_example(value TEXT)"))
    with monkeypatch.context() as patcher:
        patcher.setattr(sqlite3, "connect", faulty_connect)
        with pytest.raises(sqlite3.OperationalError, match="synthetic backup interruption"):
            if migration:
                migrations.migrate(str(path), target=schema.SCHEMA_VERSION + 1)
            else:
                with MemoryEngine.open(str(path), read_only=True) as e:
                    e.backup(str(destination))
    assert not destination.exists()
    assert not Path(str(destination) + "-wal").exists()
    assert not Path(str(destination) + "-shm").exists()
    assert not Path(str(destination) + "-journal").exists()
    assert path.read_bytes() == before
    if migration:
        assert migrations.migrate(str(path), target=schema.SCHEMA_VERSION + 1).changed
    else:
        with MemoryEngine.open(str(path), read_only=True) as e:
            e.backup(str(destination))
    with MemoryEngine.open(str(destination), read_only=True) as e:
        assert e.open_report.sealed and e.revision == baseline


def test_failed_backup_reseal_removes_incomplete_copy(cartridge, monkeypatch):
    from memory_fabric import cartridge as cartridge_module
    path, _, baseline = cartridge
    destination = path.parent / "backup.sqlite"
    before = path.read_bytes()
    def failed_seal(conn):
        raise sqlite3.OperationalError("synthetic reseal interruption")
    with MemoryEngine.open(str(path), read_only=True) as e:
        with monkeypatch.context() as patcher:
            patcher.setattr(cartridge_module, "fingerprint", failed_seal)
            with pytest.raises(sqlite3.OperationalError, match="synthetic reseal interruption"):
                e.backup(str(destination))
        assert not destination.exists()
        e.backup(str(destination))
    assert path.read_bytes() == before
    with MemoryEngine.open(str(destination), read_only=True) as e:
        assert e.open_report.sealed and e.revision == baseline


def test_close_reads_session_count_after_locking_writer(cartridge):
    """Hold the write lock until the other handle attempts to start its write."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    path, _, revision = cartridge
    first = MemoryEngine.open(str(path))
    ready, go, starting = Event(), Event(), Event()

    def competing_close():
        other = MemoryEngine.open(str(path))
        ready.set()
        assert go.wait(10)

        def trace(sql):
            if sql.lstrip().upper().startswith("BEGIN"):
                starting.set()

        other.cart.conn.set_trace_callback(trace)
        other.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(competing_close)
        try:
            assert ready.wait(10)
            first.cart.conn.execute("BEGIN IMMEDIATE")
            go.set()
            assert starting.wait(10)
        finally:
            go.set()
            first.close()
        task.result(timeout=10)

    with MemoryEngine.open(str(path), read_only=True) as check:
        assert check.cart.conn.execute(
            "SELECT value FROM meta WHERE key='open_sessions'").fetchone()[0] == "0"
        assert check.open_report.sealed
        assert check.revision == revision


def test_last_writer_retries_when_peer_releases_wal_during_close(cartridge, monkeypatch):
    """An earlier handle can still hold WAL briefly after its count decrement."""
    path, _, revision = cartridge
    connect = sqlite3.connect
    peer = None
    attempts = []

    class LastWriter(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if peer is None or sql != "PRAGMA journal_mode = DELETE":
                return super().execute(sql, *args, **kwargs)
            attempts.append(sql)
            try:
                return super().execute(sql, *args, **kwargs)
            finally:
                # Drop the real SQLite lock only after the first mode switch.
                if len(attempts) == 1:
                    peer.close()

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", lambda *a, **kw: connect(*a, factory=LastWriter, **kw))
        writer = MemoryEngine.open(str(path))
    with closing(connect(str(path))) as peer:
        assert peer.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        peer.execute("SELECT value FROM meta WHERE key='seal'").fetchall()
        writer.close()
    with MemoryEngine.open(str(path), read_only=True) as check:
        assert check.cart.conn.execute(
            "SELECT value FROM meta WHERE key='open_sessions'").fetchone()[0] == "0"
        assert check.open_report.sealed
        assert check.revision == revision
    assert not Path(str(path) + "-wal").exists()
    assert not Path(str(path) + "-shm").exists()
