"""Tests voor de warmtepomp-push: eenheden, stand, payload, weglaten, fouten, EEBUS.

Zelfde aanpak als test_appliances: `heatpump.py` importeert niets van Home
Assistant en wordt via het pad geladen.
Draaien: `python3 -m pytest tests/` (of `uvx pytest tests/`).
"""

import importlib.util
from pathlib import Path

_PATH = Path(__file__).parent.parent / "custom_components" / "slimhuys" / "heatpump.py"
_spec = importlib.util.spec_from_file_location("heatpump", _PATH)
hp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hp)

TS = "2026-12-17T10:15:00+01:00"


# ----- Eenheden -----

def test_power_is_converted_to_whole_watts():
    assert hp.power_w("1450", "W") == 1450
    assert hp.power_w("1.45", "kW") == 1450
    assert hp.power_w("0.0052", "MW") == 5200
    assert hp.power_w("812.6", None) == 813  # zonder eenheid: W


def test_power_with_energy_unit_is_rejected():
    assert hp.power_w("12", "kWh") is None
    assert hp.power_w("12", "Wh") is None


def test_small_negative_power_is_zero_large_negative_is_dropped():
    # Meetruis rond stilstand is 0 W; ver onder nul is een verkeerde sensor.
    assert hp.power_w("-3", "W") == 0
    assert hp.power_w("-1500", "W") is None


def test_energy_counters_are_converted_to_kwh():
    assert hp.energy_kwh("3812400", "Wh") == 3812.4
    assert hp.energy_kwh("3812.4", "kWh") == 3812.4
    assert hp.energy_kwh("14.205", "MWh") == 14205.0
    # Zonder eenheid laten staan, zoals `_read_energy_kwh` bij de batterij.
    assert hp.energy_kwh("12.5", None) == 12.5


def test_energy_with_power_unit_or_negative_is_rejected():
    assert hp.energy_kwh("1450", "W") is None
    assert hp.energy_kwh("-1", "kWh") is None


def test_temperature_units():
    assert hp.temperature_c("35.2", "°C") == 35.2
    assert hp.temperature_c("95", "°F") == 35.0
    assert hp.temperature_c("308.15", "K") == 35.0
    assert hp.temperature_c("35", "bar") is None


def test_unavailable_and_garbage_are_none():
    for bad in ("unavailable", "unknown", "", None, "nan", "inf", "abc"):
        assert hp.power_w(bad, "W") is None
        assert hp.energy_kwh(bad, "kWh") is None
        assert hp.temperature_c(bad, "°C") is None


def test_binary_on_off():
    assert hp.binary_on("on") is True
    assert hp.binary_on("off") is False
    assert hp.binary_on("unavailable") is None


# ----- Stand (mode) -----

def test_climate_uses_hvac_action_not_state():
    # State "heat" is de instelling; hvac_action is wat de pomp nu doet.
    assert hp.map_mode("climate", "heat", {"hvac_action": "idle"}) == "idle"
    assert hp.map_mode("climate", "auto", {"hvac_action": "defrosting"}) == "defrosting"


def test_climate_without_action_only_reports_off():
    assert hp.map_mode("climate", "off", {}) == "off"
    assert hp.map_mode("climate", "heat", {}) is None


def test_sensor_select_and_water_heater_pass_state_through():
    assert hp.map_mode("sensor", "hot_water", {}) == "hot_water"
    assert hp.map_mode("select", "Verwarmen", {}) == "Verwarmen"
    assert hp.map_mode("water_heater", "heat_pump", {}) == "heat_pump"


def test_mode_is_cleaned_and_truncated_to_24():
    long = "domestic hot water heating with\nbackup heater"
    out = hp.map_mode("sensor", long, {})
    assert len(out) == 24 and "\n" not in out


def test_mode_unavailable_is_none():
    assert hp.map_mode("sensor", "unavailable", {}) is None
    assert hp.map_mode("climate", "unavailable", {"hvac_action": "heating"}) is None


# ----- Velden lezen uit een HA-state -----

def test_read_value_from_climate_attributes_in_system_unit():
    attrs = {"current_temperature": 68, "temperature": 69.8, "hvac_action": "heating"}
    assert hp.read_value("room_temp_c", "climate.vr940", "heat", attrs, "°F") == 20.0
    assert hp.read_value("room_setpoint_c", "climate.vr940", "heat", attrs, "°F") == 21.0
    assert hp.read_value("mode", "climate.vr940", "heat", attrs, "°F") == "heating"


def test_read_value_from_water_heater():
    attrs = {"current_temperature": 48.0}
    assert hp.read_value("dhw_temp_c", "water_heater.boiler", "eco", attrs, "°C") == 48.0


def test_read_value_drops_temperatures_outside_server_limits():
    # Eén uitschieter mag de batch niet laten weigeren (422).
    unit = {"unit_of_measurement": "°C"}
    assert hp.read_value("flow_temp_c", "sensor.flow", "120", unit) is None
    assert hp.read_value("outdoor_temp_c", "sensor.out", "-55", unit) is None
    assert hp.read_value("room_setpoint_c", "sensor.sp", "45", unit) is None
    assert hp.read_value("outdoor_temp_c", "sensor.out", "4.5", unit) == 4.5


def test_read_value_power_and_energy_use_unit_attribute():
    assert hp.read_value("power_w", "sensor.p", "1.45", {"unit_of_measurement": "kW"}) == 1450
    assert hp.read_value("heat_kwh_total", "sensor.h", "14205000", {"unit_of_measurement": "Wh"}) == 14205.0


def test_read_value_unavailable_climate_is_none():
    assert hp.read_value("room_temp_c", "climate.x", "unavailable", {"current_temperature": 20}) is None


def test_read_value_unknown_field_is_none():
    assert hp.read_value("nonsense", "sensor.x", "1", {}) is None


# ----- Payload -----

def _values(**overrides):
    values = {
        "power_w": 1450, "heat_power_w": 5200, "electric_kwh_total": 3812.4,
        "heat_kwh_total": 14205.0, "mode": "heating", "outdoor_temp_c": 4.5,
        "flow_temp_c": 35.2, "return_temp_c": 30.1, "dhw_temp_c": 48.0,
        "room_temp_c": 20.4, "room_setpoint_c": 20.5, "boiler_active": False,
    }
    values.update(overrides)
    return values


def test_full_hybrid_reading_matches_contract_example():
    reading = hp.build_reading(TS, _values(), hp.KIND_HYBRID)
    assert reading == {"timestamp": TS, **_values()}


def test_boiler_only_for_hybrid():
    reading = hp.build_reading(TS, _values(boiler_active=True), hp.KIND_FULL)
    assert "boiler_active" not in reading


def test_unavailable_values_are_omitted_not_zero():
    reading = hp.build_reading(
        TS, _values(heat_power_w=None, dhw_temp_c=None, mode=None), hp.KIND_FULL
    )
    for key in ("heat_power_w", "dhw_temp_c", "mode"):
        assert key not in reading
    assert reading["power_w"] == 1450


def test_zero_power_is_a_measurement():
    assert hp.build_reading(TS, {"power_w": 0}, hp.KIND_FULL) == {"timestamp": TS, "power_w": 0}


def test_sample_without_power_is_skipped():
    assert hp.build_reading(TS, _values(power_w=None), hp.KIND_HYBRID) is None


def test_meta_defaults_to_stable_id_per_entry():
    meta = hp.build_meta("01JABCDEF", name="Warmtepomp", brand="Vaillant", kind="hybride")
    assert meta == {
        "external_id": "ha-01JABCDEF-heatpump", "name": "Warmtepomp",
        "brand": "Vaillant", "kind": "hybride",
    }
    assert hp.build_meta("01JABCDEF")["external_id"] == meta["external_id"]


def test_meta_serial_wins_and_limits_are_respected():
    meta = hp.build_meta(
        "e1", external_id="  VR940-12345 ", brand="B" * 40, model="aroTHERM plus",
        kind="onzin", rated_power_kw="7",
    )
    assert meta["external_id"] == "VR940-12345"
    assert len(meta["brand"]) == 32
    assert meta["kind"] == "volledig"
    assert meta["rated_power_kw"] == 7.0


def test_meta_drops_impossible_rated_power():
    assert "rated_power_kw" not in hp.build_meta("e1", rated_power_kw=0.1)
    assert "rated_power_kw" not in hp.build_meta("e1", rated_power_kw=500)


# ----- Foutafhandeling -----

def test_error_classification():
    amb = 'HTTP 422: {"type":"https://slimhuys.nl/errors/ambiguous-heat-pump"}'
    assert hp.classify_error(422, amb) == "ambiguous"
    assert hp.classify_error(422, 'HTTP 422: {"message":"power_w required"}') == "rejected"
    assert hp.classify_error(401, "401: nope") == "auth"
    assert hp.classify_error(403, "403: viewer") == "auth"
    assert hp.classify_error(404, "HTTP 404") == "missing"
    assert hp.classify_error(503, "HTTP 503") == "transient"
    assert hp.classify_error(None, "timeout") == "transient"


def test_buffer_take_limits_and_restore_keeps_order():
    buf = hp.ReadingBuffer(maxlen=10)
    for i in range(5):
        buf.add({"i": i})
    buf.add(None)  # sample zonder vermogen telt niet
    assert len(buf) == 5
    batch = buf.take(limit=3)
    assert [r["i"] for r in batch] == [0, 1, 2]
    buf.add({"i": 5})
    buf.restore(batch)
    assert [r["i"] for r in buf.take()] == [0, 1, 2, 3, 4, 5]


def test_buffer_restore_drops_oldest_when_full():
    buf = hp.ReadingBuffer(maxlen=4)
    for i in range(3):
        buf.add({"i": i})
    batch = buf.take()
    for i in range(3, 6):
        buf.add({"i": i})
    buf.restore(batch)
    assert [r["i"] for r in buf.take()] == [2, 3, 4, 5]


def test_buffer_is_bounded():
    buf = hp.ReadingBuffer(maxlen=hp.BUFFER_MAX)
    for i in range(hp.BUFFER_MAX + 50):
        buf.add({"i": i})
    assert len(buf) == hp.BUFFER_MAX
    assert len(buf.take()) <= hp.MAX_READINGS_PER_REQUEST


# ----- Auto-detectie EEBUS-add-on -----

SKI = "5859fe434472f43bfd73ee53122a60ab25626c04"


def _mqtt(entity_id, key, **kw):
    return {
        "entity_id": entity_id, "platform": "mqtt",
        "unique_id": f"slimhuys_eebus_{SKI}_{key}", **kw,
    }


def _vr940(**kw):
    return [
        _mqtt("sensor.vaillant_vr940_power", "heatpumpappliance_3_acpowertotal_1",
              manufacturer="Vaillant", model="VR940", **kw),
        _mqtt("sensor.vaillant_vr940_outdoor_temperature", "temperaturesensor_7_outsideairtemperature_1"),
        _mqtt("sensor.vaillant_vr940_hot_water_temperature", "dhwcircuit_5_1_1_dhwtemperature_2"),
        _mqtt("sensor.vaillant_vr940_room_temperature", "hvacroom_6_roomairtemperature_3"),
        _mqtt("climate.vaillant_vr940_heating", "heating"),
        _mqtt("sensor.vaillant_vr940_connected", "connected"),
        _mqtt("switch.vaillant_vr940_power_limit_active", "power_limit_active"),
    ]


def test_detects_eebus_add_on():
    assert hp.detect_eebus(_vr940()) == {
        "power": "sensor.vaillant_vr940_power",
        "outdoor_temp": "sensor.vaillant_vr940_outdoor_temperature",
        "dhw_temp": "sensor.vaillant_vr940_hot_water_temperature",
        "room_temp": "sensor.vaillant_vr940_room_temperature",
        "room_setpoint": "climate.vaillant_vr940_heating",
        "brand": "Vaillant",
        "model": "VR940",
    }


def test_eebus_brand_defaults_to_vaillant():
    found = hp.detect_eebus([
        _mqtt("sensor.hp_power", "heatpumpappliance_3_acpowertotal_1"),
    ])
    assert found == {"power": "sensor.hp_power", "brand": "Vaillant"}


def test_eebus_without_power_is_not_suggested():
    entities = [e for e in _vr940() if "power" not in e["entity_id"]]
    assert hp.detect_eebus(entities) == {}


def test_no_guessing_for_other_entities():
    # Andere merken of andere MQTT-apparaten: geen voorstel, ook al lijkt de naam erop.
    entities = [
        {"entity_id": "sensor.heatpump_power", "platform": "mqtt", "unique_id": "zigbee_123_power"},
        {"entity_id": "sensor.daikin_power", "platform": "daikin_onecta", "unique_id": "slimhuys_eebus_x_heatpumpappliance_3_acpowertotal_1"},
        {"entity_id": "sensor.ebus_power", "platform": "mqtt", "unique_id": "ebusd_heatpumpappliance_acpowertotal"},
    ]
    assert hp.detect_eebus(entities) == {}


def test_disabled_eebus_entities_are_ignored():
    entities = _vr940()
    entities[0]["disabled"] = True
    assert hp.detect_eebus(entities) == {}
