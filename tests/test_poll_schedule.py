"""Tests voor het uitgelijnde ophaalmoment van de prijs-coordinator.

Zelfde aanpak als test_p1_sensors: de module via het pad laden, zonder HA.
Draaien: `python3 -m pytest tests/`.
"""

import importlib.util
from pathlib import Path

_PATH = Path(__file__).parent.parent / "custom_components" / "slimhuys" / "poll_schedule.py"
_spec = importlib.util.spec_from_file_location("poll_schedule", _PATH)
ps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ps)


def test_every_quarter_boundary_is_a_poll_moment():
    # De kern van de fix: na elke kwartierwissel direct een nieuwe prijs.
    for minute in (0, 15, 30, 45):
        assert minute in ps.POLL_MINUTES


def test_poll_rate_stays_every_five_minutes():
    # Niet vaker dan vroeger: 12 requests per uur.
    assert len(ps.POLL_MINUTES) == 12
    assert all(b - a == 5 for a, b in zip(ps.POLL_MINUTES, ps.POLL_MINUTES[1:]))


def test_offset_is_stable_for_the_same_installation():
    assert ps.poll_offset_seconds("entry-abc") == ps.poll_offset_seconds("entry-abc")


def test_offset_stays_within_bounds():
    for i in range(500):
        off = ps.poll_offset_seconds(f"entry-{i}")
        assert ps.MIN_OFFSET_SECONDS <= off <= ps.MAX_OFFSET_SECONDS


def test_offsets_spread_installations():
    # Niet alle installaties op dezelfde seconde.
    offsets = {ps.poll_offset_seconds(f"entry-{i}") for i in range(500)}
    assert len(offsets) > 20
