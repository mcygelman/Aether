"""MF-T03: independent numerical checks of note and link decay.

The oracle integrates a log survival rate over chronological intervals, using
Decimal and Python's datetime directly. It does not call production date,
phase, adjustment, or strength helpers. Literal hand vectors also check the
oracle itself. SQL fixtures are synthetic rows in an in-memory cartridge;
direct row setup exercises storage overrides, not an owner-facing write API.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext

import pytest

from memory_fabric import decay


T0 = "2026-11-01T00:00:00Z"
DAY = Decimal(86400)
FLOOR = Decimal("0.1")


def moment(text):
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def seconds(delta):
    return (Decimal(delta.days) * DAY + Decimal(delta.seconds)
            + Decimal(delta.microseconds) / Decimal(1_000_000))


def at(days=0, seconds_after=0):
    return (moment(T0) + timedelta(days=days, seconds=seconds_after)).isoformat()


@dataclass(frozen=True)
class Case:
    refreshed: str = T0
    switch: str = at(1)
    now: str = at(2)
    importance: str = "0.8"
    slow: str = "0.1"
    fast: str = "0.5"
    adjust: str = "0"
    set_at: str | None = None
    until: str | None = None


def reference(case, *, adjustment=True):
    """Independent piecewise integration; final clipping follows the contract."""
    with localcontext() as ctx:
        ctx.prec = 60
        start, end, change = map(moment, (case.refreshed, case.now, case.switch))
        log_survival = Decimal(0)
        if end > start:
            boundaries = sorted({start, end} | ({change} if start < change < end else set()))
            for left, right in zip(boundaries, boundaries[1:]):
                midpoint = left + (right - left) / 2
                rate = Decimal(case.slow if midpoint < change else case.fast)
                log_survival += (Decimal(1) - rate).ln() * seconds(right - left) / DAY
        value = Decimal(case.importance) * log_survival.exp()
        if adjustment:
            nudge = Decimal(case.adjust)
            if case.set_at is not None and case.until is not None:
                begins, expires = moment(case.set_at), moment(case.until)
                if expires <= begins or end >= expires:
                    nudge = Decimal(0)
                elif end > begins:
                    nudge *= seconds(expires - end) / seconds(expires - begins)
            value += nudge
        if value < FLOOR:
            return FLOOR
        if value > 1:
            return Decimal(1)
        return +value


HAND_CASES = [
    pytest.param(Case(switch=at(5), fast="0.75"), "0.648", id="two-slow-days"),
    pytest.param(Case(), "0.36", id="one-slow-one-fast"),
    pytest.param(Case(switch=T0), "0.2", id="fast-from-refresh"),
    pytest.param(Case(refreshed=at(1), switch=T0), "0.4", id="refresh-after-switch"),
    pytest.param(Case(switch=at(.5), now=at(1), slow="0.19", fast="0.75"),
                 "0.36", id="two-half-days"),
    pytest.param(Case(slow="0", fast="0", now=at(3650)), "0.8", id="zero-rates"),
    pytest.param(Case(refreshed=at(5)), "0.8", id="future-refresh"),
    pytest.param(Case(now=at(1000)), "0.1", id="floor"),
    pytest.param(Case(now=T0, adjust="0.4"), "1", id="ceiling"),
    pytest.param(Case(now=T0, adjust="-0.9"), "0.1", id="negative-clamp"),
    pytest.param(Case(slow="0", fast="0", adjust="-0.4", set_at=T0, until=at(4)),
                 "0.6", id="half-expired-negative-adjustment"),
    pytest.param(Case(slow="0", fast="0", adjust="0.1", set_at=at(3), until=at(5)),
                 "0.9", id="future-adjustment-is-not-amplified"),
    pytest.param(Case(slow="0", fast="0", adjust="0.1", set_at=T0, until=at(2)),
                 "0.8", id="adjustment-exactly-expired"),
    pytest.param(Case(slow="0", fast="0", adjust="0.1", set_at=at(3), until=at(1)),
                 "0.8", id="nonpositive-adjustment-span"),
    pytest.param(Case(slow="0", fast="0", adjust="0.1", until=at(1)),
                 "0.9", id="missing-adjustment-start-is-permanent"),
]


@pytest.mark.parametrize("case, expected", HAND_CASES)
def test_reference_python_and_sql_match_literal_hand_vectors(engine, clock, case, expected):
    expected = float(Decimal(expected))
    assert float(reference(case)) == pytest.approx(expected, abs=1e-14, rel=0)
    assert python_note(case) == pytest.approx(expected, abs=1e-14, rel=0)
    note, _ = sql_strengths(engine, clock, case)
    assert note == pytest.approx(expected, abs=1e-13, rel=0)


def python_note(case):
    return decay.note_strength(
        float(case.importance), case.refreshed, case.switch, case.now,
        float(case.slow), float(case.fast), float(FLOOR), float(case.adjust),
        case.set_at, case.until,
    )


BOUNDARIES = [
    pytest.param(Case(now=at(1, -1)), id="switch-minus-one-second"),
    pytest.param(Case(now=at(1)), id="switch-exact"),
    pytest.param(Case(now=at(1, 1)), id="switch-plus-one-second"),
    pytest.param(Case(refreshed=at(.125), switch=at(.625), now=at(1.375)),
                 id="fractional-day-phases"),
    pytest.param(Case(refreshed=at(3), switch=at(4)), id="future-refresh-and-switch"),
    pytest.param(Case(refreshed=at(3), switch=T0), id="future-refresh-past-switch"),
    pytest.param(Case(refreshed=at(-1), switch=at(-2), now=T0), id="all-fast"),
    pytest.param(Case(switch=at(3)), id="all-slow"),
    pytest.param(Case(slow="0", fast="0.999999", now=at(1, 1)),
                 id="fast-rate-near-one-one-second"),
    pytest.param(Case(slow="0.999999", fast="0", switch=at(0, 1), now=at(.5)),
                 id="slow-rate-near-one-one-second"),
    pytest.param(Case(adjust="-0.2", set_at=T0, until=at(4)), id="negative-nudge"),
    pytest.param(Case(adjust="0.2", set_at=T0, until=at(4)), id="positive-nudge"),
    pytest.param(Case(adjust="0.2", set_at=T0, until=at(1)), id="expired-nudge"),
    pytest.param(Case(adjust="-0.2", set_at=T0), id="permanent-nudge"),
    pytest.param(Case(adjust="0.2", set_at=at(3), until=at(3)), id="zero-span-nudge"),
    pytest.param(Case(refreshed="2026-10-31T20:00:00-04:00",
                      switch="2026-11-01T19:00:00-05:00",
                      now="2026-11-02T05:30:00+05:30"), id="mixed-timezones"),
    pytest.param(Case(refreshed="2026-11-01T00:00:00-04:00",
                      switch="2026-11-02T00:00:00-05:00",
                      now="2026-11-02T00:00:00-05:00"), id="dst-day-is-25-hours"),
    pytest.param(Case(refreshed="2028-02-28T12:00:00Z",
                      switch="2028-02-29T12:00:00Z",
                      now="2028-03-01T12:00:00Z"), id="leap-day"),
]


def sql_strengths(engine, clock, case, slow_override=None, fast_override=None):
    """Create synthetic storage rows; never open or mutate an existing cartridge."""
    engine.tune_profile("project_fact", reason="independent numerical fixture",
                        slow_rate=float(case.slow), fast_rate=float(case.fast))
    a = engine.remember("Oracle sample", "Synthetic data", "project fact")
    b = engine.remember("Oracle endpoint", "Synthetic data", "project fact")
    link = engine.link(a, b, "context", .8)
    with engine.cart.transaction() as conn:
        conn.execute(
            "UPDATE notes SET importance_override=?,refreshed_at=?,switch_at=?,"
            "slow_rate_override=?,fast_rate_override=?,adjust=?,adjust_set_at=?,adjust_until=? "
            "WHERE note_id=?",
            (float(case.importance), case.refreshed, case.switch, slow_override, fast_override,
             float(case.adjust), case.set_at, case.until, a),
        )
        conn.execute(
            "UPDATE links SET strength=?,refreshed_at=?,switch_at=?,slow_rate=?,fast_rate=? "
            "WHERE link_id=?",
            (float(case.importance), case.refreshed, case.switch,
             float(case.slow) if slow_override is None else slow_override,
             float(case.fast) if fast_override is None else fast_override, link),
        )
    clock.set(case.now)
    engine.cart.sync_clock()
    note = engine.cart.conn.execute(
        "SELECT strength FROM temp.note_state WHERE note_id=?", (a,)).fetchone()[0]
    relation = engine.cart.conn.execute(
        "SELECT strength FROM temp.link_state WHERE link_id=?", (link,)).fetchone()[0]
    return note, relation


@pytest.mark.parametrize("case", BOUNDARIES)
def test_python_and_sql_against_independent_interval_oracle(engine, clock, case):
    note_expected = float(reference(case))
    link_expected = float(reference(case, adjustment=False))
    assert python_note(case) == pytest.approx(note_expected, abs=1e-13, rel=0)
    assert decay.link_strength(float(case.importance), case.refreshed, case.switch, case.now,
                               float(case.slow), float(case.fast), float(FLOOR)) == pytest.approx(
                                   link_expected, abs=1e-13, rel=0)
    note, link = sql_strengths(engine, clock, case)
    # SQLite julianday uses binary64 day values: at modern dates one ULP is
    # about 40 microseconds. Even the near-one rate vectors stay within 1e-8.
    assert note == pytest.approx(note_expected, abs=1e-8, rel=0)
    assert link == pytest.approx(link_expected, abs=1e-8, rel=0)


@pytest.mark.parametrize("slow_override,fast_override", [
    pytest.param(None, None, id="inherit-both"),
    pytest.param(0.0, None, id="zero-slow-overrides-profile"),
    pytest.param(None, 0.0, id="zero-fast-overrides-profile"),
    pytest.param(0.0, 0.0, id="zero-both-overrides-profile"),
    pytest.param(.02, .03, id="nonzero-overrides-profile"),
])
def test_zero_storage_overrides_are_values_not_missing(engine, clock, slow_override, fast_override):
    case = Case()
    effective = replace(case,
                        slow=case.slow if slow_override is None else str(slow_override),
                        fast=case.fast if fast_override is None else str(fast_override))
    note, link = sql_strengths(engine, clock, case, slow_override, fast_override)
    expected = float(reference(effective))
    assert python_note(effective) == pytest.approx(expected, abs=1e-13, rel=0)
    assert note == pytest.approx(expected, abs=1e-13, rel=0)
    assert link == pytest.approx(expected, abs=1e-13, rel=0)


def test_decay_is_monotone_bounded_and_switch_continuous():
    case = Case(slow="0.01", fast="0.4")
    instants = [at(seconds_after=-1), T0, at(.5), at(1, -1), at(1), at(1, 1), at(2), at(30)]
    values = [python_note(replace(case, now=instant)) for instant in instants]
    assert all(.1 <= value <= 1 for value in values)
    assert all(left >= right for left, right in zip(values, values[1:]))
    before, exact, after = values[3:6]
    assert before - exact < .00001 and exact - after < .00001
    assert exact == pytest.approx(.792, abs=1e-14, rel=0)
