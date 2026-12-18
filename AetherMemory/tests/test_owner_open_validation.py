"""Trusted owner assertions must precede persistent open-time mutations.

All cartridges are disposable fictional fixtures. These checks must not access
resident minds or change tamper/revision policy; expected_owner is an optional
exact identity assertion on the connection that is actually opened.
"""
import pytest

from memory_fabric import FixedClock, MemoryEngine, MemoryFabricError
from memory_fabric.cartridge import Cartridge


@pytest.fixture
def owner_path(tmp_path):
    path = tmp_path / "fictional-owner.sqlite"
    with MemoryEngine.create(str(path), "FictionalOwner", seed_resources=False,
                             clock=FixedClock("2026-01-01T00:00:00Z")) as engine:
        engine.remember("Fictional widget", "The widget is violet.", "project fact")
    return path


@pytest.mark.parametrize("opener", [Cartridge.open, MemoryEngine.open])
@pytest.mark.parametrize("read_only", [False, True])
@pytest.mark.parametrize("expected_owner", ["DifferentOwner", "fictionalowner", " FictionalOwner", "FictionalOwner "])
def test_mismatched_owner_refusal_leaves_exact_file_and_no_sidecars(owner_path, opener, read_only, expected_owner):
    before = owner_path.read_bytes()
    before_files = set(owner_path.parent.iterdir())
    opened = None
    try:
        with pytest.raises(MemoryFabricError, match="owner.*mismatch"):
            opened = opener(str(owner_path), expected_owner=expected_owner, read_only=read_only)
    finally:
        if opened is not None:
            opened.close()
    assert owner_path.read_bytes() == before
    assert set(owner_path.parent.iterdir()) == before_files


@pytest.mark.parametrize("opener", [Cartridge.open, MemoryEngine.open])
@pytest.mark.parametrize("expected_owner", ["", " \t\n", 0, False, [], {}, b"FictionalOwner"])
def test_invalid_owner_assertion_is_rejected_before_connect(owner_path, monkeypatch, opener, expected_owner):
    before = owner_path.read_bytes()

    def must_not_connect(*args, **kwargs):
        raise AssertionError("invalid expected_owner must be rejected before opening SQLite")

    monkeypatch.setattr(Cartridge, "_connect", must_not_connect)
    with pytest.raises(MemoryFabricError, match="expected_owner.*nonblank string"):
        opener(str(owner_path), expected_owner=expected_owner)
    assert owner_path.read_bytes() == before


def test_matching_owner_readonly_open_preserves_bytes(owner_path):
    before = owner_path.read_bytes()
    with MemoryEngine.open(str(owner_path), expected_owner="FictionalOwner", read_only=True) as engine:
        assert engine.agent_id == "FictionalOwner"
        assert engine.cart.read_only
        assert engine.cart.conn.execute("SELECT count(*) FROM notes").fetchone()[0] == 1
    assert owner_path.read_bytes() == before


def test_matching_owner_allows_existing_writable_initialization(owner_path):
    with MemoryEngine.open(str(owner_path), expected_owner="FictionalOwner") as engine:
        assert engine.agent_id == "FictionalOwner"
        assert engine.cart.conn.execute("SELECT count(*) FROM notes").fetchone()[0] == 3
        engine.bind_session("FictionalOwner", "trusted-fixture-session")
        assert engine.cart.session_id == "trusted-fixture-session"


@pytest.mark.parametrize("options", [{}, {"expected_owner": None}])
def test_optional_owner_assertion_preserves_unbound_open_compatibility(owner_path, options):
    with MemoryEngine.open(str(owner_path), **options) as engine:
        assert engine.agent_id == "FictionalOwner"

