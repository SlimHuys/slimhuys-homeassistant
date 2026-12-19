"""Tests voor de foutafhandeling van de P1-push (Reparaties-meldingen).

Zelfde aanpak als test_heatpump: `p1_push.py` importeert niets van Home
Assistant en wordt via het pad geladen. Ook de vertalingen worden gecontroleerd:
een placeholder die in de code wel en in de tekst niet bestaat (of andersom)
geeft in HA een kapotte melding.
Draaien: `python3 -m pytest tests/` (of `uvx pytest tests/`).
"""

import importlib.util
import json
import re
from pathlib import Path

_DIR = Path(__file__).parent.parent / "custom_components" / "slimhuys"
_spec = importlib.util.spec_from_file_location("p1_push", _DIR / "p1_push.py")
p1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(p1)


# ----- classify_error -----

def test_auth_errors_block():
    assert p1.classify_error(401, "401: {}") == "auth"
    assert p1.classify_error(403, '403: {"detail":"Viewers kunnen geen metingen aanleveren."}') == "auth"


def test_unpinned_key_is_auth_not_validation():
    msg = 'HTTP 422: {"type":"https://slimhuys.nl/errors/unpinned-key","status":422}'
    assert p1.classify_error(422, msg) == "auth"


def test_other_client_errors_are_rejected():
    assert p1.classify_error(422, 'HTTP 422: {"message":"The readings.0.timestamp field is required."}') == "rejected"
    assert p1.classify_error(400, "HTTP 400: bad") == "rejected"


def test_outages_stay_silent():
    for status in (500, 502, 503, 404, 408, 429, None):
        assert p1.classify_error(status, "x") == "transient", status
    assert p1.classify_error(None, "timeout") == "transient"


# ----- server_reason -----

def test_reason_from_problem_details():
    msg = ('HTTP 422: {"type":"https://slimhuys.nl/errors/unpinned-key",'
           '"title":"API-key niet gekoppeld aan huis","status":422,'
           '"detail":"Deze API-key heeft geen huis-binding."}')
    assert p1.server_reason(msg) == "Deze API-key heeft geen huis-binding."


def test_reason_from_truncated_json():
    # De client kapt de body af op 200 tekens; dan faalt json.loads.
    msg = '403: {"title":"Forbidden","detail":"Viewers kunnen geen metingen aanleveren.","instance":"/v1/me/rea'
    assert p1.server_reason(msg) == "Viewers kunnen geen metingen aanleveren."


def test_reason_falls_back_to_title_and_message():
    assert p1.server_reason('HTTP 422: {"title":"Ongeldig"}') == "Ongeldig"
    assert p1.server_reason('HTTP 422: {"message":"The given data was invalid."}') == "The given data was invalid."


def test_reason_unescapes_json_strings():
    msg = 'HTTP 422: {"detail":"Caf\\u00e9 \\"huis\\"","status":4'
    assert p1.server_reason(msg) == 'Café "huis"'


def test_reason_strips_html_and_whitespace():
    msg = "HTTP 400: <html><body><h1>400 Bad Request</h1>\n</body></html>"
    assert p1.server_reason(msg) == "400 Bad Request"


def test_reason_never_empty():
    assert p1.server_reason("HTTP 400: ") == "geen reden opgegeven"
    assert p1.server_reason("") == "geen reden opgegeven"


def test_sanitize_removes_braces_and_caps_length():
    # HA leest {…} in een melding als placeholder.
    assert "{" not in p1.sanitize("a {b} c") and "}" not in p1.sanitize("a {b} c")
    long = p1.sanitize("x" * 1000)
    assert len(long) == p1.MAX_REASON_LEN
    assert long.endswith("…")
    assert p1.sanitize("regel 1\nregel 2") == "regel 1 regel 2"


def test_sanitize_blocks_markdown_links_and_html():
    out = p1.sanitize("Klik [hier](https://evil.example) <script>x</script> `code`")
    for ch in "[]<>`{}":
        assert ch not in out
    reason = p1.server_reason('HTTP 422: {"detail":"zie [dit](http://x)"}')
    assert "[" not in reason and "](" not in reason


# ----- unreadable_sensors / UnavailableTracker -----

def test_unreadable_sensors():
    states = {
        "sensor.p1_energy_import": "1234.5",
        "sensor.p1_energy_export": "unavailable",
        "sensor.p1_power": None,  # entiteit bestaat niet (hernoemd)
        "sensor.x": "unknown",
        "sensor.y": "aan",
        "sensor.z": "0",
    }
    assert p1.unreadable_sensors(states) == [
        "sensor.p1_energy_export", "sensor.p1_power", "sensor.x", "sensor.y",
    ]
    assert p1.unreadable_sensors({"sensor.a": "1"}) == []


def test_tracker_waits_for_grace_period():
    t = p1.UnavailableTracker(grace=600)
    assert t.update(["sensor.a"], now=100) is False
    assert t.update(["sensor.a"], now=699) is False
    assert t.update(["sensor.a"], now=700) is True
    assert t.update(["sensor.a", "sensor.b"], now=800) is True


def test_tracker_resets_when_sensors_recover():
    t = p1.UnavailableTracker(grace=600)
    t.update(["sensor.a"], now=0)
    assert t.update([], now=500) is False
    # Klok begint opnieuw: een korte hik later is nog geen melding.
    assert t.update(["sensor.a"], now=900) is False
    assert t.update(["sensor.a"], now=1500) is True


def test_default_grace_is_ten_minutes():
    assert p1.UnavailableTracker().grace == 600


# ----- vertalingen -----

PLACEHOLDERS = {
    p1.ISSUE_REFUSED: {"status", "reason"},
    p1.ISSUE_SENSORS_UNAVAILABLE: {"entities"},
}


def test_issue_translations_exist_with_matching_placeholders():
    for name in ("strings.json", "translations/en.json", "translations/nl.json"):
        issues = json.loads((_DIR / name).read_text())["issues"]
        for key, expected in PLACEHOLDERS.items():
            assert key in issues, f"{key} ontbreekt in {name}"
            text = issues[key]["title"] + issues[key]["description"]
            assert set(re.findall(r"\{(\w+)\}", text)) == expected, (name, key)


def test_issue_names_match_translation_keys():
    assert p1.ISSUE_REFUSED == "p1_push_refused"
    assert p1.ISSUE_SENSORS_UNAVAILABLE == "p1_sensors_unavailable"


def test_init_uses_the_constants_and_cleans_up():
    src = (_DIR / "__init__.py").read_text()
    for const in ("ISSUE_REFUSED", "ISSUE_SENSORS_UNAVAILABLE"):
        assert f"translation_key=p1_push.{const}" in src
        # Bij unload ingetrokken, anders blijft een melding na verwijderen staan.
        assert f"p1_push.{const}" in src.split("async_unload_entry", 1)[1]


# ----- eigen sensoren en optionele teruglevering (v1.23.0) -----

def test_own_slimhuys_sensor_is_dropped_as_source():
    # Situatie bij een klant: geen exportsensor van de HomeWizard, en de
    # wizard zette de eigen dagsensor op teruglevering.
    own = {"sensor.slimhuys_frank_energie_teruggeleverd_vandaag", "sensor.slimhuys_frank_energie_huidige_prijs"}
    cfg = {
        "p1_consumption_sensor": "sensor.p1_meter_energy_import",
        "p1_delivery_sensor": "sensor.slimhuys_frank_energie_teruggeleverd_vandaag",
        "p1_power_sensor": "sensor.p1_meter_power",
        "p1_gas_sensor": None,
    }
    cleaned, dropped = p1.drop_own_entities(cfg, own)
    assert cleaned == {
        "p1_consumption_sensor": "sensor.p1_meter_energy_import",
        "p1_delivery_sensor": None,
        "p1_power_sensor": "sensor.p1_meter_power",
        "p1_gas_sensor": None,
    }
    assert dropped == ["sensor.slimhuys_frank_energie_teruggeleverd_vandaag"]


def test_foreign_sensors_are_kept():
    cfg = {"a": "sensor.p1_meter_energy_export", "b": None}
    assert p1.drop_own_entities(cfg, set()) == (cfg, [])


def _load(name):
    spec = importlib.util.spec_from_file_location(name, _DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_no_delivery_sensor_means_zero_delivery():
    # Zonder teruglevering-sensor is de lijst leeg; de push stuurt dan 0.
    sensors = _load("p1_sensors")
    assert sensors.sum_registers([]) == 0
    assert sensors.sum_registers([None]) is None


def test_push_does_not_require_delivery():
    src = (_DIR / "__init__.py").read_text()
    assert "if not (enabled and consumption and power):" in src
    assert "enabled and consumption and delivery and power" not in src
    assert "p1_push.drop_own_entities(" in src


def test_wizard_has_no_blind_delivery_fallback_and_skips_own_entities():
    src = (_DIR / "config_flow.py").read_text()
    assert "energy_sensors[1]" not in src
    assert "vol.Required(CONF_P1_DELIVERY" not in src
    assert src.count("_optional_sensor(CONF_P1_DELIVERY,") == 2  # setup + opties
    # De P1-lijsten lezen alleen via de gefilterde bron.
    start = src.index("def _energy_sensors(hass)")
    end = src.index("def _has_battery_candidates")
    assert 'hass.states.async_all("sensor")' not in src[start:end]


# ----- eigen sensoren ook buiten de P1-stap (v1.24.0) -----
# config_flow.py en __init__.py importeren Home Assistant en zijn hier niet te
# laden; deze tests bewaken daarom de bron: elke keuzelijst sluit de eigen
# sensoren uit en elke push leest via de filterende `_source_getter`.

def _func_body(src: str, name: str) -> str:
    start = src.index(f"def {name}(")
    nxt = src.find("\ndef ", start + 1)
    return src[start: nxt if nxt != -1 else len(src)]


def test_every_entity_selector_excludes_own_sensors():
    src = (_DIR / "config_flow.py").read_text()
    calls = [m.start() for m in re.finditer(r"EntitySelectorConfig\(", src)]
    calls = [c for c in calls if not src[max(0, c - 30):c].rstrip().endswith("import (")]
    assert calls, "geen EntitySelectorConfig gevonden"
    for pos in calls:
        # Tot de sluitende haak van deze aanroep.
        depth, i = 0, src.index("(", pos)
        while True:
            depth += {"(": 1, ")": -1}.get(src[i], 0)
            if depth == 0:
                break
            i += 1
        assert "exclude_entities=" in src[pos:i], src[pos:i]


def test_schema_callers_strip_own_defaults():
    src = (_DIR / "config_flow.py").read_text()
    for fn in ("_battery_schema", "_solar_schema", "_charger_schema",
               "_heatpump_schema", "_heatpump_daily_schema"):
        uses = re.findall(rf"{fn}\(([^)]*)\)", src.split(f"def {fn}(", 1)[1])
        assert uses, fn
        for args in uses:
            assert args.startswith("*_without_own(self.hass,"), (fn, args)


def test_battery_step_detection_ignores_own_sensors():
    src = (_DIR / "config_flow.py").read_text()
    body = _func_body(src, "_has_battery_candidates")
    assert "_p1_candidate_states(hass)" in body
    assert 'hass.states.async_all("sensor")' not in body


def test_every_push_reads_config_through_source_getter():
    src = (_DIR / "__init__.py").read_text()
    for fn in ("_maybe_start_battery_push", "_maybe_start_solar_push",
               "_maybe_start_charger_push", "_maybe_start_heatpump_push",
               "_maybe_start_heatpump_daily_push"):
        body = _func_body(src, fn)
        assert "_get = _source_getter(hass, entry," in body, fn
        assert "def _get(key" not in body, fn
    assert "_own_entity_ids(hass)" in _func_body(src, "_maybe_start_appliance_push")
    assert "_get.own" in _func_body(src, "_maybe_start_heatpump_daily_push")


def test_source_getter_drops_own_string_values():
    body = _func_body((_DIR / "__init__.py").read_text(), "_source_getter")
    assert "isinstance(value, str) and value in own" in body
    assert "return None" in body
