"""Owner-open refusal must preserve a substituted synthetic cartridge.

Exercise the real adapter with a deterministic path substitution at its open
boundary. Never open resident profiles, contact services, or modify source.
"""
import os

import pytest

from aether.memory import fabric as adapter


def create_fixture(package, path, owner, seeded):
    with package.MemoryEngine.create(str(path), owner, seed_resources=seeded,
                                     clock=package.FixedClock("2026-01-01T00:00:00Z")) as engine:
        engine.remember("Fictional widget", "The fictional widget is violet.", "project fact")


@pytest.mark.parametrize("seeded", [False, True])
@pytest.mark.parametrize("extra_options", [{}, {"expected_owner": None}, {"expected_owner": "fictional-bob"}])
def test_owner_open_refuses_swapped_path_without_mutating_replacement(tmp_path, monkeypatch, seeded, extra_options):
    package = adapter.memory_fabric()
    target, replacement = tmp_path / "selected.sqlite", tmp_path / "replacement.sqlite"
    create_fixture(package, target, "fictional-alice", seeded)
    create_fixture(package, replacement, "fictional-bob", seeded)
    replacement_before = replacement.read_bytes()
    original_open = adapter.open_engine
    observed = []

    def substitute_after_preflight(path, **kwargs):
        read_only = kwargs.get("read_only", False)
        observed.append(read_only)
        if not read_only:
            os.replace(replacement, target)
        return original_open(path, **kwargs)

    monkeypatch.setattr(adapter, "open_engine", substitute_after_preflight)
    opened = None
    try:
        with pytest.raises(package.MemoryFabricError, match="owner.*mismatch"):
            opened = adapter.open_owner_engine(str(target), owner_id="fictional-alice", session_id="trusted-session",
                                              clock=package.FixedClock("2026-01-02T00:00:00Z"), **extra_options)
    finally:
        if opened is not None:
            opened.close()
    assert observed == [True, False]
    assert target.read_bytes() == replacement_before
    assert set(tmp_path.iterdir()) == {target}


@pytest.mark.parametrize("field", ["owner_id", "session_id"])
@pytest.mark.parametrize("invalid", [None, "", " \t\n", 0, False, [], {}])
def test_untrusted_owner_or_session_input_is_rejected_before_any_open(monkeypatch, field, invalid):
    package = adapter.memory_fabric()
    args = {"owner_id": "fictional-owner", "session_id": "trusted-session", field: invalid}

    def must_not_open(*args, **kwargs):
        raise AssertionError("trusted binding must be validated before opening a cartridge")

    monkeypatch.setattr(adapter, "open_engine", must_not_open)
    with pytest.raises(package.MemoryFabricError, match="owner.*session"):
        adapter.open_owner_engine("unused-synthetic-path.sqlite", **args)

