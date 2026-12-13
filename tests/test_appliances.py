"""Tests voor de apparaten-push: eenheden, registry-koppeling, nulls, ids, batches.

Zelfde aanpak als test_p1_sensors: `appliances.py` importeert niets van Home
Assistant en wordt via het pad geladen.
Draaien: `python3 -m pytest tests/` (of `uvx pytest tests/`).
"""

import importlib.util
import re
from pathlib import Path

_PATH = Path(__file__).parent.parent / "custom_components" / "slimhuys" / "appliances.py"
_spec = importlib.util.spec_from_file_location("appliances", _PATH)
ap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ap)

ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def _energy(entity_id, state_class="total_increasing", unit="kWh", **kw):
    return {
        "entity_id": entity_id, "device_class": "energy",
        "state_class": state_class, "unit": unit, "disabled": False, **kw,
    }


def _power(entity_id, unit="W"):
    return {
        "entity_id": entity_id, "device_class": "power",
        "state_class": "measurement", "unit": unit, "disabled": False,
    }


# ----- Eenheden -----

def test_power_units_are_converted_to_watt():
    assert ap.power_w("12.34", "W") == 12.3
    assert ap.power_w("1.5", "kW") == 1500.0
    assert ap.power_w("0.002", "MW") == 2000.0
    # Zonder eenheid: W, de HA-standaard voor device_class power.
    assert ap.power_w("40", None) == 40.0


def test_power_with_energy_unit_is_rejected():
    assert ap.power_w("12", "kWh") is None
    assert ap.power_w("12", "Wh") is None


def test_energy_units_are_converted_to_kwh():
    assert ap.energy_kwh("1234", "Wh") == 1.234
    assert ap.energy_kwh("12.5", "kWh") == 12.5
    assert ap.energy_kwh("0.0021", "MWh") == 2.1


def test_energy_without_or_with_wrong_unit_is_rejected():
    # Geen stille aanname: een Wh-teller als kWh is een factor 1000 fout.
    assert ap.energy_kwh("12", None) is None
    assert ap.energy_kwh("12", "W") is None
    assert ap.energy_kwh("-1", "kWh") is None


# ----- Null-afhandeling -----

def test_unavailable_and_non_numeric_become_null():
    for raw in ("unavailable", "unknown", "", None, "aan", "nan", "inf"):
        assert ap.power_w(raw, "W") is None, raw
        assert ap.energy_kwh(raw, "kWh") is None, raw


def test_reading_without_any_value_is_dropped():
    assert ap.make_reading("2026-12-13T10:00:00+01:00", None, None) is None
    assert ap.make_reading("2026-12-13T10:00:00+01:00", 5.0, None) == {
        "timestamp": "2026-12-13T10:00:00+01:00", "power_w": 5.0, "energy_kwh_total": None,
    }
    assert ap.make_reading("t", None, 1.2)["power_w"] is None


# ----- external_id en naam -----

def test_external_id_is_the_registry_uuid():
    uuid = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
    assert ap.external_id_for(uuid, "sensor.stekker_power") == uuid


def test_external_id_without_registry_is_stable_and_valid():
    a = ap.external_id_for(None, "sensor.stekker_keuken_power")
    assert a == ap.external_id_for(None, "sensor.stekker_keuken_power")
    assert a != ap.external_id_for(None, "sensor.andere_power")
    # Underscores uit de entity_id mogen niet in het id terechtkomen.
    assert ID_RE.match(a)


def test_external_id_ignores_registry_id_outside_the_contract():
    bad = "x" * 65
    assert ID_RE.match(ap.external_id_for(bad, "sensor.a"))
    assert ID_RE.match(ap.external_id_for("met spatie", "sensor.a"))


def test_name_prefers_device_then_friendly_name():
    assert ap.appliance_name("Wasmachine", "Stekker Vermogen", "sensor.x") == "Wasmachine"
    assert ap.appliance_name(None, "Stekker Vermogen", "sensor.x") == "Stekker Vermogen"
    assert ap.appliance_name(None, None, "sensor.x") == "sensor.x"
    assert ap.appliance_name("  ", "", "sensor.x") == "sensor.x"
    assert len(ap.appliance_name("a" * 200, None, "sensor.x")) == 80


def test_shared_device_uses_sensor_name():
    assert ap.appliance_name(
        "Stekkerdoos", "Stekkerdoos Uitgang 1", "sensor.x", shared_device=True
    ) == "Stekkerdoos Uitgang 1"


# ----- Registry-koppeling vermogen → energie -----

def test_energy_sensor_on_same_device_is_found():
    candidates = [
        _power("sensor.wasmachine_power"),
        _energy("sensor.wasmachine_energy"),
        {"entity_id": "sensor.wasmachine_voltage", "device_class": "voltage",
         "state_class": "measurement", "unit": "V", "disabled": False},
    ]
    assert ap.pick_energy_sensor("sensor.wasmachine_power", candidates) == "sensor.wasmachine_energy"


def test_no_energy_sensor_means_power_only():
    assert ap.pick_energy_sensor("sensor.lamp_power", [_power("sensor.lamp_power")]) is None


def test_energy_candidate_needs_total_state_class_and_energy_unit():
    assert ap.pick_energy_sensor("sensor.a_power", [_energy("sensor.a_energy", state_class="measurement")]) is None
    assert ap.pick_energy_sensor("sensor.a_power", [_energy("sensor.a_energy", unit="W")]) is None
    assert ap.pick_energy_sensor("sensor.a_power", [_energy("sensor.a_energy", disabled=True)]) is None
    assert ap.pick_energy_sensor("sensor.a_power", [_energy("sensor.a_energy", state_class="total")]) == "sensor.a_energy"
    assert ap.pick_energy_sensor("sensor.a_power", [_energy("sensor.a_energy", unit="Wh")]) == "sensor.a_energy"


def test_total_increasing_wins_over_total():
    candidates = [_energy("sensor.a_energy_x", state_class="total"), _energy("sensor.a_energy_y")]
    assert ap.pick_energy_sensor("sensor.a_power", candidates) == "sensor.a_energy_y"


def test_power_strip_matches_each_outlet_to_its_own_counter():
    powers = ["sensor.doos_uitgang_1_power", "sensor.doos_uitgang_2_power"]
    candidates = [
        *(_power(p) for p in powers),
        _energy("sensor.doos_uitgang_1_energy"),
        _energy("sensor.doos_uitgang_2_energy"),
        _energy("sensor.doos_energy"),  # teller van de hele doos
    ]
    assert ap.pick_energy_sensor(powers[0], candidates, powers) == "sensor.doos_uitgang_1_energy"
    assert ap.pick_energy_sensor(powers[1], candidates, powers) == "sensor.doos_uitgang_2_energy"


def test_power_strip_total_counter_is_not_assigned_to_one_outlet():
    powers = ["sensor.doos_uitgang_1_power", "sensor.doos_uitgang_2_power"]
    candidates = [*(_power(p) for p in powers), _energy("sensor.doos_energy")]
    assert ap.pick_energy_sensor(powers[0], candidates, powers) is None


# ----- Buffer en payload -----

def _reading(ts, power=1.0, energy=None):
    return ap.make_reading(ts, power, energy)


def test_at_most_one_sample_per_five_seconds():
    buf = ap.ApplianceBuffer()
    assert buf.add("a", 100.0, _reading("t1"))
    assert not buf.add("a", 103.0, _reading("t2"))
    assert "a" in buf.pending
    assert buf.add("a", 105.0, _reading("t3"))
    assert "a" not in buf.pending
    batches = buf.take_batches({"a": "Wasmachine"})
    assert [r["timestamp"] for r in batches[0]["appliances"][0]["readings"]] == ["t1", "t3"]


def test_heartbeat_due_after_sixty_seconds():
    buf = ap.ApplianceBuffer()
    assert buf.heartbeat_due("a", 0.0)
    buf.add("a", 10.0, _reading("t"))
    assert not buf.heartbeat_due("a", 69.0)
    assert buf.heartbeat_due("a", 70.0)


def test_empty_reading_is_not_buffered():
    buf = ap.ApplianceBuffer()
    assert not buf.add("a", 0.0, None)
    assert buf.take_batches({"a": "x"}) == []


def test_payload_matches_contract():
    buf = ap.ApplianceBuffer()
    buf.add("uuid-1", 0.0, ap.make_reading("2026-12-13T10:00:00+01:00", 1500.0, 12.345))
    buf.add("uuid-2", 0.0, ap.make_reading("2026-12-13T10:00:00+01:00", None, 3.0))
    assert buf.take_batches({"uuid-1": "Waterkoker", "uuid-2": "Vriezer"}) == [{
        "appliances": [
            {"external_id": "uuid-1", "name": "Waterkoker", "readings": [
                {"timestamp": "2026-12-13T10:00:00+01:00", "power_w": 1500.0, "energy_kwh_total": 12.345},
            ]},
            {"external_id": "uuid-2", "name": "Vriezer", "readings": [
                {"timestamp": "2026-12-13T10:00:00+01:00", "power_w": None, "energy_kwh_total": 3.0},
            ]},
        ],
    }]
    # Buffer is na het ophalen leeg.
    assert buf.take_batches({}) == []


def test_batches_hold_at_most_50_appliances_and_120_readings():
    buf = ap.ApplianceBuffer()
    for i in range(51):
        buf.add(f"a{i}", 0.0, _reading("t"))
    for n in range(130):
        buf.add("a0", 5.0 * (n + 1), _reading(f"t{n}"))
    batches = buf.take_batches({})
    assert [len(b["appliances"]) for b in batches] == [50, 1]
    readings = batches[0]["appliances"][0]["readings"]
    assert len(readings) == 120
    # De nieuwste blijven bewaard, oplopend in tijd.
    assert readings[-1]["timestamp"] == "t129"


def test_restore_keeps_order_after_failed_push():
    buf = ap.ApplianceBuffer()
    buf.add("a", 0.0, _reading("t1"))
    failed = buf.take_batches({"a": "x"})
    buf.add("a", 5.0, _reading("t2"))  # kwam binnen tijdens de mislukte push
    buf.restore(failed)
    readings = buf.take_batches({"a": "x"})[0]["appliances"][0]["readings"]
    assert [r["timestamp"] for r in readings] == ["t1", "t2"]
