import copy
import json
import os

import pytest

from memory_fabric import simulator
from memory_fabric.__main__ import main

SCENARIOS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scenarios")


def test_whole_scenario_library_passes():
    reports = simulator.run_library(SCENARIOS)
    assert len(reports) >= 8
    failing = [r.render() for r in reports if not r.passed]
    assert not failing, "\n".join(failing)


def test_bench_detects_a_wrong_expectation():
    scenario = copy.deepcopy(simulator.load_scenario(os.path.join(SCENARIOS, "01_upstairs_door.json")))
    scenario["steps"][3]["expect_surface"] = ["door_code"]     # deliberately wrong
    report = simulator.run_scenario(scenario)
    assert not report.passed
    assert "door_code" in report.render()


def test_calibration_overrides_change_outcomes():
    scenario = simulator.load_scenario(os.path.join(SCENARIOS, "01_upstairs_door.json"))
    # if project facts barely decayed after the switch, the stale path would still surface
    report = simulator.run_scenario(scenario, profiles={"project_fact": {"fast_rate": 0.001}})
    assert not report.passed


def _scenario(steps):
    return {"name": "Synthetic simulator regression", "start": "2026-10-06T09:00:00Z",
            "memories": [{"id": "fact", "title": "Current fact", "kind": "project fact",
                          "tags": ["current"]}], "steps": steps}


def test_empty_library_cannot_pass_cli(tmp_path, capsys):
    assert main(["simulate", str(tmp_path)]) == 1
    assert "no scenarios" in capsys.readouterr().out.lower()
    with pytest.raises(simulator.ScenarioError, match="no scenarios"):
        simulator.run_library(str(tmp_path))


@pytest.mark.parametrize("steps", [
    [],
    [{"day": 0, "do": "load", "ids": ["fact"]}],
    [{"day": 0, "do": "recall", "tags": ["current"]}],
    [{"day": 0, "do": "check"}],
    [{"day": 0, "do": "recall", "tags": ["current"], "expect_surface": []}],
])
def test_expectation_free_scenario_is_rejected_before_execution(steps, monkeypatch):
    def unexpected_engine(*args, **kwargs):
        pytest.fail("invalid scenario must be rejected before creating its engine")

    monkeypatch.setattr(simulator.MemoryEngine, "create", unexpected_engine)
    with pytest.raises(simulator.ScenarioError, match="meaningful expectation"):
        simulator.run_scenario(_scenario(steps))


@pytest.mark.parametrize("step", [
    {"day": 0, "do": "recoll", "tags": ["current"]},
    {"day": 0, "do": "recall", "tags": ["current"], "expect_surfaec": ["fact"]},
    {"day": 0, "do": "recall", "tags": ["current"], "expect_surface": "fact"},
    {"day": 0, "do": "recall", "tags": ["current"], "expect_above": [["fact"]]},
    {"day": 0, "do": "recall", "tags": ["current"], "expect_first": []},
    {"day": 0, "do": "load", "ids": ["fact"], "expect_surface": ["missing"]},
    {"day": 0, "do": "load"},
    {"day": 0, "do": "load", "ids": "fact"},
    {"day": 0, "do": "check", "expect_note_count": True},
    {"day": 0, "do": "check", "expect_note_count": -1},
    {"do": "check", "expect_note_count": 1},
    {"day": "tomorrow", "do": "check", "expect_note_count": 1},
    {"day": float("nan"), "do": "check", "expect_note_count": 1},
])
def test_malformed_step_cannot_hide_behind_a_valid_check(step, monkeypatch):
    def unexpected_engine(*args, **kwargs):
        pytest.fail("malformed steps must be rejected before creating their engine")

    monkeypatch.setattr(simulator.MemoryEngine, "create", unexpected_engine)
    with pytest.raises(simulator.ScenarioError, match="step 1"):
        simulator.run_scenario(_scenario([
            step, {"day": 1, "do": "check", "expect_note_count": 1},
        ]))


def test_action_execution_is_separate_from_outcome_assertions():
    scenario = _scenario([
        {"day": 0, "do": "load", "ids": ["fact"]},
        {"day": 1, "do": "check", "expect_note_count": 1},
        {"day": 1, "do": "recall", "tags": ["current"],
         "expect_surface": ["fact"], "expect_absent": ["future"]},
    ])
    scenario["memories"].append({"id": "future", "title": "Future fact",
                                 "kind": "project fact", "tags": ["current"], "at_day": 2})
    report = simulator.run_scenario(scenario)
    assert report.passed
    assert report.counts == (3, 3)  # Existing per-step API is preserved.
    assert [check.assertions for check in report.checks] == [0, 1, 2]
    assert report.assertion_counts == (3, 3)
    assert "3/3 assertions" in report.render()
    assert "3 steps" in report.render()
    assert "ran" in report.render()
    assert "3/3 assertions" in simulator.render_library([report])


def test_empty_report_is_not_a_success():
    report = simulator.ScenarioReport("empty", "synthetic")
    assert not report.passed
    assert "FAIL" in report.render()


def test_valid_zero_count_expectation_and_false_expectation_control_cli(tmp_path, capsys):
    path = tmp_path / "case.json"
    scenario = _scenario([{"day": 0, "do": "check", "expect_note_count": 0}])
    scenario["memories"] = []
    path.write_text(json.dumps(scenario), encoding="utf-8")
    assert main(["simulate", str(tmp_path)]) == 0
    assert "1/1 assertions" in capsys.readouterr().out
    scenario["steps"][0]["expect_note_count"] = 1
    path.write_text(json.dumps(scenario), encoding="utf-8")
    assert main(["simulate", str(tmp_path)]) == 1
    assert "expected 1 notes, found 0" in capsys.readouterr().out


@pytest.mark.parametrize("expectation", [
    {"expect_absent": ["typo"]},
    {"expect_surface": ["typo"]},
    {"expect_first": "typo"},
    {"expect_above": [["fact", "typo"]]},
])
def test_expectation_ids_must_name_declared_memories(expectation):
    step = {"day": 0, "do": "recall", "tags": ["current"], **expectation}
    with pytest.raises(simulator.ScenarioError, match="undeclared.*typo"):
        simulator.run_scenario(_scenario([step]))


def test_runtime_scenario_failure_closes_its_engine(monkeypatch):
    from memory_fabric.errors import MemoryFabricError

    created = []
    create = simulator.MemoryEngine.create

    def capture_engine(*args, **kwargs):
        engine = create(*args, **kwargs)
        created.append(engine)
        return engine

    monkeypatch.setattr(simulator.MemoryEngine, "create", capture_engine)
    scenario = _scenario([
        {"day": 0, "do": "load", "ids": ["fact"]},
        {"day": 3, "do": "check", "expect_note_count": 1},
    ])
    scenario["memories"][0]["at_day"] = 2  # Load occurs before this note exists.
    try:
        with pytest.raises(MemoryFabricError, match="unknown note"):
            simulator.run_scenario(scenario)
        assert len(created) == 1 and created[0].cart._closed
    finally:
        for engine in created:
            if not engine.cart._closed:
                engine.close()
