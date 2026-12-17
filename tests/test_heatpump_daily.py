"""Tests voor de dagcijfers van myVAILLANT → `POST /v1/me/heatpump/daily`.

Zelfde aanpak als test_heatpump: `heatpump.py` importeert niets van Home
Assistant en wordt via het pad geladen. `api.py` laden we met een nep-aiohttp
om de vorm van de request te controleren zonder netwerk.
Draaien: `uvx pytest tests/ -q`.
"""

import asyncio
import importlib
import importlib.util
import json
import sys
import types
from datetime import date, datetime, timezone
from pathlib import Path

_PKG_DIR = Path(__file__).parent.parent / "custom_components" / "slimhuys"
_spec = importlib.util.spec_from_file_location("heatpump_daily_hp", _PKG_DIR / "heatpump.py")
hp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hp)

TODAY = date(2026, 12, 17)
YESTERDAY = date(2026, 12, 16)


# ----- Dag bepalen -----

def test_day_from_last_reset_in_utc_is_the_dutch_day():
    # Middernacht NL in de winter = 23:00 UTC de dag ervoor.
    assert hp.daily_date("2026-12-16T23:00:00+00:00") == TODAY
    assert hp.daily_date("2026-12-17T00:00:00+01:00") == TODAY


def test_day_from_last_reset_in_summer_time():
    # Zomertijd: middernacht NL = 22:00 UTC de dag ervoor.
    assert hp.daily_date("2026-06-30T22:00:00+00:00") == date(2026, 7, 1)


def test_day_from_last_reset_tolerates_utc_midnight_and_slightly_early_resets():
    # UTC-middernacht is 01:00 NL: nog steeds dezelfde dag.
    assert hp.daily_date("2026-12-17T00:00:00+00:00") == TODAY
    # Een begin-van-de-dag dat net vóór middernacht NL valt bedoelt de dag erna.
    assert hp.daily_date("2026-12-16T23:30:00+01:00") == TODAY


def test_after_midnight_yesterdays_total_stays_yesterday():
    # Om 00:20 staat de sensor nog op het totaal van gisteren: last_reset wint
    # van "nu" en van last_updated.
    last_updated = datetime(2026, 12, 16, 23, 20, tzinfo=timezone.utc)  # 00:20 NL
    assert hp.daily_date("2026-12-15T23:00:00+00:00", last_updated) == YESTERDAY


def test_day_from_datetime_and_naive_values():
    assert hp.daily_date(datetime(2026, 12, 16, 23, 0, tzinfo=timezone.utc)) == TODAY
    assert hp.daily_date("2026-12-17T00:00:00") == TODAY  # naïef = NL-tijd
    assert hp.daily_date("2026-12-16T23:00:00Z") == TODAY


def test_without_last_reset_the_day_comes_from_last_updated():
    late = datetime(2026, 12, 16, 22, 59, tzinfo=timezone.utc)  # 23:59 NL
    early = datetime(2026, 12, 16, 23, 1, tzinfo=timezone.utc)  # 00:01 NL
    assert hp.daily_date(None, late) == YESTERDAY
    assert hp.daily_date(None, early) == TODAY
    assert hp.daily_date("onzin", early) == TODAY
    assert hp.daily_date(None, None) is None


# ----- Eén sensor lezen -----

def test_wh_kwh_and_mwh_are_converted():
    reset = "2026-12-16T23:00:00+00:00"
    assert hp.read_daily("14200", "Wh", reset) == (TODAY, 14.2)
    assert hp.read_daily("14.2", "kWh", reset) == (TODAY, 14.2)
    assert hp.read_daily("0.0142", "MWh", reset) == (TODAY, 14.2)


def test_unavailable_unknown_and_bad_units_are_dropped():
    reset = "2026-12-16T23:00:00+00:00"
    assert hp.read_daily("unavailable", "Wh", reset) is None
    assert hp.read_daily("unknown", "Wh", reset) is None
    assert hp.read_daily("-5", "Wh", reset) is None
    assert hp.read_daily("nan", "Wh", reset) is None
    # Geen eenheid: niet raden (Wh als kWh lezen geeft 1000× te veel).
    assert hp.read_daily("300", None, reset) is None
    assert hp.read_daily("1200", "W", reset) is None
    assert hp.read_daily("12", "Wh", None, None) is None


def test_energy_unit_check():
    for unit in ("Wh", "kWh", "MWh", "kilowatt-hour"):
        assert hp.is_energy_unit(unit)
    for unit in (None, "", "W", "kW", "°C", "%"):
        assert not hp.is_energy_unit(unit)


# ----- Dagen opbouwen -----

def test_build_days_sums_devices_per_field_and_day():
    days = hp.build_days(
        [
            ("electric_heating_kwh", TODAY, 10.0),   # buitenunit
            ("electric_heating_kwh", TODAY, 0.4),    # hydraulisch station
            ("heat_heating_kwh", TODAY, 41.2),
            ("electric_heating_kwh", YESTERDAY, 12.0),  # nog niet gereset
        ],
        TODAY,
    )
    assert days == [
        {"date": "2026-12-16", "electric_heating_kwh": 12.0},
        {"date": "2026-12-17", "electric_heating_kwh": 10.4, "heat_heating_kwh": 41.2},
    ]


def test_build_days_drops_fields_outside_limits_not_the_request():
    days = hp.build_days(
        [
            ("electric_dhw_kwh", TODAY, 500.0),
            ("electric_heating_kwh", TODAY, 500.1),
            ("heat_heating_kwh", TODAY, 2500.0),
            ("heat_dhw_kwh", TODAY, 2600.0),
        ],
        TODAY,
    )
    assert days == [{"date": "2026-12-17", "electric_dhw_kwh": 500.0, "heat_heating_kwh": 2500.0}]


def test_build_days_limits_apply_after_summing():
    days = hp.build_days(
        [("electric_heating_kwh", TODAY, 300.0), ("electric_heating_kwh", TODAY, 300.0)],
        TODAY,
    )
    assert days == []  # dag zonder geldige velden gaat niet mee


def test_build_days_skips_future_too_old_and_unknown_fields():
    days = hp.build_days(
        [
            ("electric_heating_kwh", date(2026, 12, 18), 1.0),
            ("electric_heating_kwh", date(2025, 11, 1), 1.0),  # > 400 dagen
            ("earned_environment_energy", TODAY, 1.0),
            ("electric_heating_kwh", TODAY, 0.0),  # 0 is een meting
        ],
        TODAY,
    )
    assert days == [{"date": "2026-12-17", "electric_heating_kwh": 0.0}]


def test_build_days_caps_at_31_newest_days():
    obs = [
        ("electric_heating_kwh", date.fromordinal(TODAY.toordinal() - n), 1.0)
        for n in range(40)
    ]
    days = hp.build_days(obs, TODAY)
    assert len(days) == hp.DAILY_MAX_DAYS
    assert days[-1]["date"] == "2026-12-17"


def test_payload_shape_matches_contract():
    meta = hp.build_meta("abc", brand="Vaillant")
    days = [{"date": "2026-12-17", "electric_heating_kwh": 14.2}]
    payload = hp.build_daily_payload(meta, days)
    assert payload == {
        "heat_pump": {"external_id": "ha-abc-heatpump", "brand": "Vaillant", "kind": "volledig"},
        "source": "myvaillant",
        "days": days,
    }
    json.dumps(payload)  # serialiseerbaar


# ----- Geheugen over middernacht -----

def test_tracker_remembers_yesterday_after_reset_and_pushes_it_once_more():
    t = hp.DailyTracker()
    t.roll(YESTERDAY)
    assert t.observe("electric_heating_kwh", "sensor.a", YESTERDAY, 11.5, YESTERDAY)
    assert t.take_dirty() == [YESTERDAY]
    assert not t.has_dirty

    # Middernacht: sensor gereset, gisteren staat nog in het geheugen.
    t.roll(TODAY)
    assert t.take_dirty() == [YESTERDAY]  # nog één keer na middernacht
    assert t.observe("electric_heating_kwh", "sensor.a", TODAY, 0.3, TODAY)
    dates = t.take_dirty()
    assert dates == [TODAY]
    t.roll(TODAY)
    assert not t.has_dirty  # zelfde dag: niet opnieuw
    assert t.build([YESTERDAY, TODAY], TODAY) == [
        {"date": "2026-12-16", "electric_heating_kwh": 11.5},
        {"date": "2026-12-17", "electric_heating_kwh": 0.3},
    ]


def test_tracker_sums_devices_only_within_the_same_day():
    t = hp.DailyTracker()
    t.roll(TODAY)
    # Buitenunit al gereset (vandaag), hydraulisch station nog op gisteren.
    t.observe("electric_heating_kwh", "sensor.unit", YESTERDAY, 10.0, TODAY)
    t.observe("electric_heating_kwh", "sensor.station", YESTERDAY, 0.5, TODAY)
    t.observe("electric_heating_kwh", "sensor.unit", TODAY, 0.2, TODAY)
    assert t.build([YESTERDAY, TODAY], TODAY) == [
        {"date": "2026-12-16", "electric_heating_kwh": 10.5},
        {"date": "2026-12-17", "electric_heating_kwh": 0.2},
    ]


def test_tracker_keeps_the_maximum_per_sensor_and_day():
    t = hp.DailyTracker()
    t.roll(TODAY)
    assert t.observe("heat_dhw_kwh", "sensor.a", TODAY, 5.0, TODAY)
    t.take_dirty()
    assert not t.observe("heat_dhw_kwh", "sensor.a", TODAY, 4.0, TODAY)  # lager: negeren
    assert not t.observe("heat_dhw_kwh", "sensor.a", TODAY, 5.0, TODAY)  # gelijk: niets nieuws
    assert not t.has_dirty
    assert t.build([TODAY], TODAY) == [{"date": "2026-12-17", "heat_dhw_kwh": 5.0}]


def test_tracker_is_bounded_to_today_and_yesterday():
    t = hp.DailyTracker()
    t.roll(TODAY)
    assert not t.observe("electric_heating_kwh", "sensor.a", date(2026, 12, 15), 1.0, TODAY)
    assert not t.observe("electric_heating_kwh", "sensor.a", date(2026, 12, 18), 1.0, TODAY)
    t.observe("electric_heating_kwh", "sensor.a", YESTERDAY, 1.0, TODAY)
    t.roll(date(2026, 12, 18))
    t.roll(date(2026, 12, 19))
    assert t.build([YESTERDAY], date(2026, 12, 19)) == []
    assert t.take_dirty() == []


def test_tracker_failed_push_puts_days_back():
    t = hp.DailyTracker()
    t.roll(TODAY)
    t.observe("electric_heating_kwh", "sensor.a", TODAY, 1.0, TODAY)
    dates = t.take_dirty()
    t.mark_dirty(dates)
    assert t.take_dirty() == [TODAY]


def test_tracker_safety_marks_everything_known():
    t = hp.DailyTracker()
    t.roll(TODAY)
    t.observe("electric_heating_kwh", "sensor.a", YESTERDAY, 1.0, TODAY)
    t.observe("electric_heating_kwh", "sensor.a", TODAY, 1.0, TODAY)
    t.take_dirty()
    t.mark_all_dirty(TODAY)
    assert t.take_dirty() == [YESTERDAY, TODAY]


def test_tracker_ignores_unknown_fields():
    t = hp.DailyTracker()
    t.roll(TODAY)
    assert not t.observe("earned_environment_energy", "sensor.a", TODAY, 1.0, TODAY)


# ----- Auto-detectie myPyllant -----

def _ent(entity_id, original_name=None, platform="mypyllant", disabled=False):
    return {
        "entity_id": entity_id,
        "platform": platform,
        "original_name": original_name,
        "disabled": disabled,
    }


def test_detects_all_six_fields_over_multiple_devices():
    entities = [
        _ent("sensor.home_device_0_arotherm_plus_consumed_electrical_energy_heating"),
        _ent("sensor.home_device_1_unitower_consumed_electrical_energy_heating"),
        _ent("sensor.home_device_0_arotherm_plus_consumed_electrical_energy_domestic_hot_water"),
        _ent("sensor.home_device_0_arotherm_plus_consumed_electrical_energy_cooling"),
        _ent("sensor.home_device_0_arotherm_plus_heat_generated_heating"),
        _ent("sensor.home_device_0_arotherm_plus_heat_generated_domestic_hot_water"),
        _ent("sensor.home_device_0_arotherm_plus_heat_generated_cooling"),
        _ent("sensor.home_device_0_arotherm_plus_earned_environment_energy_heating"),
    ]
    found = hp.detect_mypyllant(entities)
    assert found == {
        "electric_heating_kwh": [
            "sensor.home_device_0_arotherm_plus_consumed_electrical_energy_heating",
            "sensor.home_device_1_unitower_consumed_electrical_energy_heating",
        ],
        "electric_dhw_kwh": ["sensor.home_device_0_arotherm_plus_consumed_electrical_energy_domestic_hot_water"],
        "electric_cooling_kwh": ["sensor.home_device_0_arotherm_plus_consumed_electrical_energy_cooling"],
        "heat_heating_kwh": ["sensor.home_device_0_arotherm_plus_heat_generated_heating"],
        "heat_dhw_kwh": ["sensor.home_device_0_arotherm_plus_heat_generated_domestic_hot_water"],
        "heat_cooling_kwh": ["sensor.home_device_0_arotherm_plus_heat_generated_cooling"],
    }


def test_detects_renamed_entity_via_original_name():
    found = hp.detect_mypyllant([
        _ent("sensor.wp_stroom_cv", "Home Device 0 aroTHERM plus Consumed Electrical Energy Heating"),
        _ent("sensor.wp_heating_2", "Home Device 0 aroTHERM plus Heat Generated Heating"),
    ])
    assert found == {
        "electric_heating_kwh": ["sensor.wp_stroom_cv"],
        "heat_heating_kwh": ["sensor.wp_heating_2"],
    }


def test_detection_ignores_other_platforms_disabled_and_non_sensors():
    found = hp.detect_mypyllant([
        _ent("sensor.x_consumed_electrical_energy_heating", platform="mqtt"),
        _ent("sensor.y_consumed_electrical_energy_heating", disabled=True),
        _ent("number.z_consumed_electrical_energy_heating"),
        _ent("sensor.home_device_0_arotherm_plus_earned_environment_energy_heating"),
        _ent("sensor.home_heating_energy_efficiency"),
    ])
    assert found == {}


# ----- Fouten (zelfde classificatie als /readings) -----

def test_error_classification_for_daily_push():
    assert hp.classify_error(401, "") == "auth"
    assert hp.classify_error(403, "") == "auth"
    assert hp.classify_error(422, '{"type":"errors/ambiguous-heat-pump"}') == "ambiguous"
    assert hp.classify_error(422, "days.0.date: in de toekomst") == "rejected"
    assert hp.classify_error(404, "") == "missing"
    assert hp.classify_error(500, "") == "transient"
    assert hp.classify_error(None, "timeout") == "transient"


# ----- Configuratie en vertalingen houden gelijke tred -----

def _load_package_module(name: str):
    """Laad een module uit het pakket zonder `__init__.py` (dat importeert HA)."""
    pkg = "slimhuys_daily_testpkg"
    if pkg not in sys.modules:
        module = types.ModuleType(pkg)
        module.__path__ = [str(_PKG_DIR)]
        sys.modules[pkg] = module
    if "aiohttp" not in sys.modules:
        fake = types.ModuleType("aiohttp")
        fake.ClientSession = object
        fake.ClientError = type("ClientError", (Exception,), {})
        fake.ClientTimeout = lambda **kw: None
        sys.modules["aiohttp"] = fake
    return importlib.import_module(f"{pkg}.{name}")


def test_const_fields_match_payload_fields():
    const = _load_package_module("const")
    assert tuple(field for field, _ in const.HEATPUMP_DAILY_FIELDS) == hp.DAILY_FIELDS
    assert const.HEATPUMP_DAILY_MIN_INTERVAL >= 300  # contract: hooguit eens per 5 min


def test_translations_have_the_daily_step_and_error():
    const = _load_package_module("const")
    keys = {key for _, key in const.HEATPUMP_DAILY_FIELDS}
    for fname in ("strings.json", "translations/en.json", "translations/nl.json"):
        data = json.loads((_PKG_DIR / fname).read_text())
        step = data["options"]["step"]["heatpump_daily"]
        assert set(step["data"]) == keys, fname
        assert "heatpump_daily_not_energy" in data["options"]["error"], fname


def test_api_posts_contract_shape():
    api = _load_package_module("api")

    class _Resp:
        status = 202

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def text(self):
            return '{"accepted": 1, "heat_pump_id": "hp_1"}'

        async def json(self, content_type=None):
            return {"accepted": 1, "heat_pump_id": "hp_1"}

    class _Session:
        def __init__(self):
            self.calls = []

        def request(self, method, url, **kwargs):
            self.calls.append((method, url, kwargs))
            return _Resp()

    session = _Session()
    client = api.SlimHuysClient(session, "https://api.example/", "geheim")
    meta = {"external_id": "ha-abc-heatpump", "kind": "volledig"}
    days = [{"date": "2026-12-17", "electric_heating_kwh": 14.2}]
    result = asyncio.run(client.push_heatpump_daily(days, meta))

    assert result == {"accepted": 1, "heat_pump_id": "hp_1"}
    method, url, kwargs = session.calls[0]
    assert method == "POST"
    assert url == "https://api.example/v1/me/heatpump/daily"
    assert kwargs["json"] == {"source": "myvaillant", "days": days, "heat_pump": meta}
    assert kwargs["headers"]["Authorization"] == "Bearer geheim"


# ----- Alleen dagcijfers, zonder vermogenssensor -----

def test_power_sensor_alone_is_enough():
    assert hp.has_push_source("sensor.wp_vermogen", {}) is True


def test_daily_figures_alone_are_enough_without_power_sensor():
    # Alleen myVAILLANT (myPyllant), geen EEBUS: dagcijfers zonder vermogen.
    daily = {"heatpump_daily_electric_heating": ["sensor.consumed_heating"]}
    assert hp.has_push_source(None, daily) is True


def test_neither_power_nor_daily_figures_has_nothing_to_push():
    empty = {"heatpump_daily_electric_heating": [], "heatpump_daily_heat_heating": []}
    assert hp.has_push_source(None, empty) is False
    assert hp.has_push_source("", {}) is False
    assert hp.has_push_source(None, None) is False
