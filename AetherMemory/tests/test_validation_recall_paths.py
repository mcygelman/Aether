"""Independent bounded-walk oracle for strongest eligible recall routes."""
from contextlib import contextmanager
import math
import random

import pytest

from memory_fabric import FixedClock, MemoryEngine


@contextmanager
def _graph(values, links, roots=("S",), *, reverse=False, max_hops=3):
    with MemoryEngine.create(":memory:", "synthetic-paths",
                             clock=FixedClock("2026-11-28T12:00:00Z"),
                             seed_resources=False) as engine:
        engine.change_setting("max_hops", max_hops)
        for note_id in sorted(values, reverse=reverse):
            engine.remember(note_id, "Synthetic " + note_id, "project fact",
                            ["query"] if note_id in roots else [],
                            note_id=note_id, importance=values[note_id])
        for a, b, strength in (list(reversed(links)) if reverse else links):
            engine.link(a, b, "context", strength)
        yield engine


def _oracle(values, links, roots=("S",), *, max_hops=3):
    """Enumerate every eligible walk, including cycles, up to the fixed bound.

    These frozen-fixture values are the independent input, not SQL/production
    reach or fan functions. Default threshold=.3, hop multiplier=.9, free fan=8.
    Only eligible intermediate steps permit further traversal. No cumulative
    multiplication of earlier edges is part of the existing reach formula.
    """
    adjacent = {note_id: [] for note_id in values}
    for a, b, strength in links:
        adjacent[a].append((b, strength))
        adjacent[b].append((a, strength))
    best = {}

    def offer(note_id, reach, hops, via):
        candidate = (reach, hops, via)
        prior = best.get(note_id)
        if prior is None or (-reach, hops, via) < (-prior[0], prior[1], prior[2]):
            best[note_id] = candidate

    def walk(source, distance):
        if distance == max_hops:
            return
        degree = len(adjacent[source])
        fan = 1 if degree <= 8 else math.sqrt(8 / degree)
        for target, strength in adjacent[source]:
            reach = strength * values[target] * .9 ** distance * fan
            if reach < .3:
                continue
            offer(target, reach, distance + 1, "link:" + source + "/context")
            walk(target, distance + 1)

    for root in roots:
        if values[root] >= .3:
            offer(root, values[root], 0, "tag:query")
            walk(root, 0)
    return best


def _assert_oracle(engine, expected):
    headers = engine.recall(["query"]).headers
    assert {h.note_id for h in headers} == set(expected)
    for header in headers:
        reach, hops, via = expected[header.note_id]
        assert header.reach == pytest.approx(round(reach, 4))
        assert header.score == pytest.approx(round(reach, 4))
        assert (header.hops, header.via) == (hops, via)
    assert [h.note_id for h in headers] == sorted(expected, key=lambda n: (-round(expected[n][0], 4), n))
    return [(h.note_id, h.reach, h.hops, h.via) for h in headers]


LONGER = [("S", "A", 1), ("S", "B", 1), ("A", "T", .4),
          ("B", "C", 1), ("C", "T", 1)]


def test_longer_stronger_route_improves_rank_and_keeps_true_distance():
    values = {n: 1 for n in ("S", "A", "B", "C", "T", "L")}
    values["D"] = .5
    links = LONGER + [("T", "L", 1)]
    expected = _oracle(values, links, roots=("S", "D"))
    assert expected["T"] == pytest.approx((.81, 3, "link:C/context"))
    # T also has a shorter, weaker route. L must still be reached at hop 3
    # through that route, even though T's best reported route takes 3 hops.
    assert expected["L"] == pytest.approx((.81, 3, "link:T/context"))
    observed = []
    for reverse in (False, True):
        with _graph(values, links, roots=("S", "D"), reverse=reverse) as engine:
            observed.append(_assert_oracle(engine, expected))
            limited = engine.recall(["query"], max_headers=6).ids()
            assert "T" in limited and "D" not in limited
    assert observed[0] == observed[1]


@pytest.mark.parametrize("max_hops, expected_reach, expected_hops, expected_via", [
    (1, None, None, None),
    (2, .36, 2, "link:A/context"),
    (3, .81, 3, "link:C/context"),
])
def test_route_improvement_obeys_hop_limit(max_hops, expected_reach, expected_hops, expected_via):
    values = {n: 1 for n in ("S", "A", "B", "C", "T")}
    with _graph(values, LONGER, max_hops=max_hops) as engine:
        _assert_oracle(engine, _oracle(values, LONGER, max_hops=max_hops))
        target = next((h for h in engine.recall(["query"]).headers if h.note_id == "T"), None)
        if expected_reach is None:
            assert target is None
        else:
            assert target.reach == pytest.approx(expected_reach)
            assert (target.hops, target.via) == (expected_hops, expected_via)


def test_equal_routes_have_stable_provenance_across_insertion_order():
    values = {n: 1 for n in ("S", "A", "B", "T")}
    links = [("S", "B", 1), ("S", "A", 1), ("B", "T", .8), ("A", "T", .8)]
    expected = _oracle(values, links)
    assert expected["T"][2] == "link:A/context"
    for reverse in (False, True):
        with _graph(values, links, reverse=reverse) as engine:
            _assert_oracle(engine, expected)


@pytest.mark.parametrize("seed", range(8))
def test_multiple_roots_cycles_and_thresholds_match_independent_walk_oracle(seed):
    rng = random.Random(seed)
    ids = ["S", "A", "B", "C", "T"]
    values = {n: rng.choice([.2, .4, .7, 1]) for n in ids}
    values["S"] = 1
    links = [(a, b, rng.choice([.2, .4, .8, 1]))
             for index, a in enumerate(ids) for b in ids[index + 1:]
             if rng.random() < .75]
    expected = _oracle(values, links, roots=("S", "B"), max_hops=5)
    observed = []
    for reverse in (False, True):
        with _graph(values, links, roots=("S", "B"), reverse=reverse, max_hops=5) as engine:
            observed.append(_assert_oracle(engine, expected))
    assert observed[0] == observed[1]


def test_high_degree_source_keeps_existing_fan_rule():
    values = {"S": 1, "T": 1, **{f"N{i}": 1 for i in range(9)}}
    links = [("S", f"N{i}", 1) for i in range(9)] + [("N0", "T", .8)]
    with _graph(values, links) as engine:
        _assert_oracle(engine, _oracle(values, links))


def test_link_improvement_preserves_direct_tag_evidence_and_bonus():
    with _graph({"S": 1, "T": .8}, [("S", "T", 1)]) as engine:
        engine.add_tags("S", ["topic"])
        engine.add_tags("T", ["topic detail", "second detail"])
        result = engine.recall(["topic", "second"])
        target = next(h for h in result.headers if h.note_id == "T")
        assert target.reach == pytest.approx(.8)  # Stronger than .8 * .9 phrase hit.
        assert target.score == pytest.approx(.9)  # Keep the second matching-tag bonus.
        assert target.matched_tags == ("second", "topic")
        assert (target.hops, target.via) == (1, "link:S/context")


def test_explicit_seed_remains_navigation_only_and_filters_still_apply():
    values = {n: 1 for n in ("S", "A", "B", "C", "T")}
    with _graph(values, LONGER, roots=()) as engine:
        result = engine.recall([], seed_note_ids=["S"])
        assert result.seed_note_ids == ("S",)
        assert "S" not in result.ids()
        target = next(h for h in result.headers if h.note_id == "T")
        assert (target.reach, target.hops, target.via) == (.81, 3, "link:C/context")
        assert not engine.recall([], seed_note_ids=["S"], categories=["Alert"]).headers
