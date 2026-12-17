"""Warmtepomp (volledig elektrisch of hybride) → `POST /v1/me/heatpump/readings`.

Alles hier is puur: geen Home Assistant-imports, zodat de tests de module via
het pad kunnen laden (zelfde aanpak als `appliances.py`). De koppeling met HA
(states, timers, repairs) zit in `__init__._maybe_start_heatpump_push`.

Contract (slimhuys-app `docs/WARMTEPOMP.md`), per request:
    {"heat_pump": {"external_id", "name", "brand", "model", "kind",
                   "rated_power_kw"},
     "readings": [                                   # 1..1000
        {"timestamp": ISO-8601 mét tijdzone,
         "power_w": elektrisch opgenomen W (verplicht, ≥ 0),
         "heat_power_w", "electric_kwh_total", "heat_kwh_total",
         "mode": vrije tekst ≤ 24, "outdoor_temp_c", "flow_temp_c",
         "return_temp_c", "dhw_temp_c", "room_temp_c", "room_setpoint_c",
         "boiler_active": alleen bij een hybride}]}

Een veld dat in HA `unavailable`/`unknown` is gaat níet mee (geen 0): een
ontbrekende waarde is "weet niet", een 0 is een meting. Zonder elektrisch
vermogen gaat de hele sample niet mee, want dat veld is verplicht.
"""
from __future__ import annotations

import math
from collections import deque
from collections.abc import Iterable
from typing import Any

KIND_FULL = "volledig"
KIND_HYBRID = "hybride"
KINDS = (KIND_FULL, KIND_HYBRID)

MAX_READINGS_PER_REQUEST = 1000
# Elke 30 s een sample; bij een storing bewaren we hooguit twee uur, daarna
# vallen de oudste eruit. Genoeg om een herstart van de server te overbruggen
# zonder dat het geheugen onbegrensd groeit.
BUFFER_MAX = 240
MODE_MAX_LENGTH = 24

# Grenzen uit de validatie van de server. Eén waarde daarbuiten geeft een 422
# op de hele batch, dus een uitschieter laten we liever alleen voor dat veld
# weg dan dat we een batch van twee uur kwijtraken.
TEMP_LIMITS: dict[str, tuple[float, float]] = {
    "outdoor_temp_c": (-50.0, 60.0),
    "flow_temp_c": (-20.0, 99.0),
    "return_temp_c": (-20.0, 99.0),
    "dhw_temp_c": (-20.0, 99.0),
    "room_temp_c": (-20.0, 60.0),
    "room_setpoint_c": (0.0, 40.0),
}
META_LIMITS = {"external_id": 64, "name": 64, "brand": 32, "model": 64}
RATED_POWER_MIN_KW = 0.5
RATED_POWER_MAX_KW = 50.0

# Een vermogenssensor die een paar watt onder nul zakt (meetruis bij
# stilstand) is 0 W. Verder onder nul is het geen opgenomen vermogen meer
# maar een verkeerd gekozen of omgekeerde sensor: dan liever niets.
NEGATIVE_POWER_TOLERANCE_W = 25

UNAVAILABLE = ("unknown", "unavailable", "none", "")

_POWER_FACTORS = {
    "w": 1.0, "watt": 1.0,
    "kw": 1000.0, "kilowatt": 1000.0,
    "mw": 1_000_000.0, "megawatt": 1_000_000.0,
}
_ENERGY_FACTORS = {
    "wh": 0.001, "watt-hour": 0.001, "watthour": 0.001,
    "kwh": 1.0, "kilowatt-hour": 1.0,
    "mwh": 1000.0, "megawatt-hour": 1000.0,
}

# Welke soort waarde een veld is; bepaalt hoe de HA-state gelezen wordt.
FIELD_KINDS: dict[str, str] = {
    "power_w": "power",
    "heat_power_w": "power",
    "electric_kwh_total": "energy",
    "heat_kwh_total": "energy",
    "mode": "mode",
    "outdoor_temp_c": "temperature",
    "flow_temp_c": "temperature",
    "return_temp_c": "temperature",
    "dhw_temp_c": "temperature",
    "room_temp_c": "temperature",
    "room_setpoint_c": "setpoint",
    "boiler_active": "binary",
}


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if str(value).strip().lower() in UNAVAILABLE:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(out):  # NaN/inf
        return None
    return out


def power_w(state: Any, unit: str | None) -> int | None:
    """Sensorwaarde → hele W. kW/MW omrekenen; een energie-eenheid is geen vermogen.

    Zonder eenheid nemen we W aan, de HA-standaard voor `device_class: power`.
    """
    value = _to_float(state)
    if value is None:
        return None
    factor = _POWER_FACTORS.get((unit or "w").strip().lower())
    if factor is None:
        return None  # Wh/kWh of iets onbekends: verkeerd gekozen sensor
    watts = value * factor
    if watts < 0:
        if watts < -NEGATIVE_POWER_TOLERANCE_W:
            return None
        return 0
    return round(watts)


def energy_kwh(state: Any, unit: str | None) -> float | None:
    """Tellerstand → kWh. Wh/MWh omrekenen, zoals `_read_energy_kwh` bij de batterij.

    Zonder eenheid laten we de waarde staan (zelfde keuze als de batterij). Een
    vermogenseenheid is geen teller; een negatieve stand ook niet.
    """
    value = _to_float(state)
    if value is None or value < 0:
        return None
    unit = (unit or "kwh").strip().lower()
    factor = _ENERGY_FACTORS.get(unit)
    if factor is None:
        return None
    return round(value * factor, 3)


def temperature_c(value: Any, unit: str | None) -> float | None:
    """Temperatuur → °C. HA rekent temperaturen om naar de systeemeenheid,
    dus een installatie in °F levert °F; K komt voor bij ruwe Modbus-sensoren.
    """
    number = _to_float(value)
    if number is None:
        return None
    u = (unit or "°c").strip().lower().replace("º", "°")
    if u in ("°f", "f", "fahrenheit"):
        number = (number - 32) * 5 / 9
    elif u in ("k", "kelvin"):
        number -= 273.15
    elif u not in ("°c", "c", "celsius"):
        return None
    return round(number, 2)


def binary_on(state: Any) -> bool | None:
    """`on`/`off` → True/False; al het andere (unavailable) → weglaten."""
    s = str(state).strip().lower() if state is not None else ""
    if s == "on":
        return True
    if s == "off":
        return False
    return None


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())  # geen regeleinden of tabs naar de server
    if text.lower() in UNAVAILABLE:
        return None
    return text[:MODE_MAX_LENGTH] or None


def map_mode(domain: str, state: Any, attributes: dict[str, Any] | None) -> str | None:
    """Stand van de warmtepomp als vrije tekst; de server vertaalt de woorden.

    - `climate`: de state is wat je *ingesteld* hebt (heat/auto), niet wat de
      warmtepomp doet. Daarom `hvac_action` (heating, idle, defrosting, …); bij
      een uitgezette thermostaat zonder action is "off" wel informatie.
    - `water_heater`, `sensor`, `select`: de state zelf (bijv. Vaillant
      "hot_water", Daikin "Heating"). Onbekende woorden mogen mee: de server
      maakt er `onbekend` van, en een nieuw merk kost dan een deploy aan de
      serverkant in plaats van een update van deze integratie.
    """
    attributes = attributes or {}
    if str(state).strip().lower() in ("unknown", "unavailable"):
        return None
    if domain == "climate":
        action = _clean_text(attributes.get("hvac_action"))
        if action:
            return action
        return "off" if str(state).strip().lower() == "off" else None
    return _clean_text(state)


def read_value(
    field: str,
    entity_id: str,
    state: Any,
    attributes: dict[str, Any] | None,
    system_temperature_unit: str | None = None,
) -> Any:
    """Lees één payload-veld uit een HA-state. None = weglaten.

    Een climate- of water_heater-entity draagt z'n temperaturen in attributen,
    in de systeemeenheid van HA; een sensor in z'n eigen `unit_of_measurement`.
    """
    kind = FIELD_KINDS.get(field)
    if kind is None:
        return None
    attributes = attributes or {}
    if state is None or str(state).strip().lower() in ("unknown", "unavailable"):
        return None
    domain = entity_id.split(".", 1)[0] if entity_id else ""
    unit = attributes.get("unit_of_measurement")

    if kind == "power":
        return power_w(state, unit)
    if kind == "energy":
        return energy_kwh(state, unit)
    if kind == "binary":
        return binary_on(state)
    if kind == "mode":
        return map_mode(domain, state, attributes)

    if domain in ("climate", "water_heater"):
        attr = "temperature" if kind == "setpoint" else "current_temperature"
        value = temperature_c(attributes.get(attr), system_temperature_unit)
    else:
        value = temperature_c(state, unit)
    if value is None:
        return None
    low, high = TEMP_LIMITS[field]
    return value if low <= value <= high else None


def build_reading(timestamp: str, values: dict[str, Any], kind: str) -> dict[str, Any] | None:
    """Eén reading, of None als het verplichte elektrische vermogen ontbreekt.

    `boiler_active` alleen bij een hybride; bij een volledig elektrische
    warmtepomp is er geen ketel en zou het veld alleen verwarren.
    """
    if values.get("power_w") is None:
        return None
    reading: dict[str, Any] = {"timestamp": timestamp}
    for key in FIELD_KINDS:
        value = values.get(key)
        if value is None:
            continue
        if key == "boiler_active" and kind != KIND_HYBRID:
            continue
        reading[key] = value
    return reading


def default_external_id(entry_id: str) -> str:
    """Stabiel per config entry: zelfde HA-installatie = zelfde warmtepomp.

    Een serienummer (als de gebruiker het invult) wint; dit is de terugval, zodat
    een huis met twee warmtepompen nooit op `ambiguous-heat-pump` strandt omdat
    deze push géén id meestuurde.
    """
    return f"ha-{entry_id}-heatpump"[: META_LIMITS["external_id"]]


def build_meta(
    entry_id: str,
    *,
    external_id: str | None = None,
    name: str | None = None,
    brand: str | None = None,
    model: str | None = None,
    kind: str | None = None,
    rated_power_kw: Any = None,
) -> dict[str, Any]:
    """Metadata-envelope waarop de server auto-provisiont."""
    meta: dict[str, Any] = {}
    ext = " ".join(str(external_id).split()) if external_id else ""
    meta["external_id"] = ext[: META_LIMITS["external_id"]] or default_external_id(entry_id)
    for key, value in (("name", name), ("brand", brand), ("model", model)):
        text = " ".join(str(value).split()) if value is not None else ""
        if text:
            meta[key] = text[: META_LIMITS[key]]
    meta["kind"] = kind if kind in KINDS else KIND_FULL
    rated = _to_float(rated_power_kw)
    if rated is not None and RATED_POWER_MIN_KW <= rated <= RATED_POWER_MAX_KW:
        meta["rated_power_kw"] = rated
    return meta


def classify_error(status: int | None, message: str) -> str:
    """Wat te doen met een mislukte push.

    - `auth`: 401/403, sleutel ingetrokken of zonder schrijfrecht → blokkeren.
    - `ambiguous`: 422 `ambiguous-heat-pump` → blokkeren tot de gebruiker kiest.
    - `rejected`: andere 422 → deze batch weggooien, opnieuw sturen helpt niet.
    - `missing`: 404 → server kent het endpoint (nog) niet; stil wachten.
    - `transient`: de rest (5xx, timeout) → backoff en opnieuw proberen.
    """
    if status in (401, 403):
        return "auth"
    if status == 422:
        return "ambiguous" if "ambiguous-heat-pump" in (message or "") else "rejected"
    if status == 404:
        return "missing"
    return "transient"


class ReadingBuffer:
    """Begrensde wachtrij van readings tussen twee pushes."""

    def __init__(self, maxlen: int = BUFFER_MAX) -> None:
        self._items: deque[dict[str, Any]] = deque(maxlen=maxlen)

    def __len__(self) -> int:
        return len(self._items)

    def add(self, reading: dict[str, Any] | None) -> None:
        if reading is not None:
            self._items.append(reading)

    def take(self, limit: int = MAX_READINGS_PER_REQUEST) -> list[dict[str, Any]]:
        out = []
        while self._items and len(out) < limit:
            out.append(self._items.popleft())
        return out

    def restore(self, readings: Iterable[dict[str, Any]]) -> None:
        """Zet een mislukte batch terug vóór wat er intussen bij kwam.

        Past niet alles meer, dan vallen de oudste weg: de nieuwste metingen
        zijn het meest waard.
        """
        merged = [*readings, *self._items]
        self._items.clear()
        self._items.extend(merged[-self._items.maxlen:] if self._items.maxlen else merged)

    def clear(self) -> None:
        self._items.clear()


# ----- Auto-detectie: SlimHuys EEBUS-add-on (Vaillant VR940) -----
#
# De add-on (repo slimhuys-eebus) publiceert via MQTT discovery met
# unique_id `slimhuys_eebus_<SKI>_<key>`. `key` is voor metingen
# `<entitytype>_<adres>_<scope>_<id>` in kleine letters, bijv.
# `heatpumpappliance_3_acpowertotal_1`; de thermostaat heet `heating`.
# Alleen de standaard topic-prefix: wie die aanpast kiest zelf.
EEBUS_UNIQUE_ID_PREFIX = "slimhuys_eebus_"
EEBUS_DEFAULT_BRAND = "Vaillant"


def _eebus_role(domain: str, key: str) -> str | None:
    if domain == "sensor":
        if key.startswith("heatpumpappliance") and "acpowertotal" in key:
            return "power"
        if "outsideairtemperature" in key:
            return "outdoor_temp"
        if "dhwtemperature" in key:
            return "dhw_temp"
        if "roomairtemperature" in key:
            return "room_temp"
    if domain == "climate" and key == "heating":
        return "room_setpoint"
    return None


def detect_eebus(entities: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Stel entities voor uit de EEBUS-add-on. Leeg dict = niets gevonden.

    `entities`: dicts met `entity_id`, `platform`, `unique_id` en optioneel
    `disabled`, `manufacturer`, `model` (uit het device-register). Alleen een
    device mét elektrisch vermogen telt: zonder dat veld is er niets te pushen.
    Geen naam-gokwerk voor andere merken; dit herkent alleen de eigen add-on.
    """
    per_device: dict[str, dict[str, Any]] = {}
    for ent in sorted(entities, key=lambda e: str(e.get("entity_id") or "")):
        if ent.get("platform") != "mqtt" or ent.get("disabled"):
            continue
        uid = str(ent.get("unique_id") or "")
        entity_id = str(ent.get("entity_id") or "")
        if not uid.startswith(EEBUS_UNIQUE_ID_PREFIX) or "." not in entity_id:
            continue
        rest = uid[len(EEBUS_UNIQUE_ID_PREFIX):]
        if "_" not in rest:
            continue
        ski, key = rest.split("_", 1)
        role = _eebus_role(entity_id.split(".", 1)[0], key)
        if role is None:
            continue
        found = per_device.setdefault(ski, {})
        found.setdefault(role, entity_id)
        if ent.get("manufacturer") and "brand" not in found:
            found["brand"] = str(ent["manufacturer"])
        if ent.get("model") and "model" not in found:
            found["model"] = str(ent["model"])

    for ski in sorted(per_device):
        found = per_device[ski]
        if "power" in found:
            found.setdefault("brand", EEBUS_DEFAULT_BRAND)
            return found
    return {}
