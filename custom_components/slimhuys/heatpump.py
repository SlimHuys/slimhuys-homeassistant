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

Onderaan staan de dagcijfers van de fabrikant (myVAILLANT via de
HA-integratie myPyllant) → `POST /v1/me/heatpump/daily`; zie het blok
"Dagcijfers van de fabrikant".
"""
from __future__ import annotations

import math
import re
from collections import deque
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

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


# ----- Dagcijfers van de fabrikant (myVAILLANT) → /v1/me/heatpump/daily -----
#
# Contract (slimhuys-app `docs/WARMTEPOMP.md`, "Dagcijfers van de fabrikant"):
#     {"heat_pump": <zelfde envelope als /readings>,
#      "source": "myvaillant",
#      "days": [{"date": "Y-m-d" (NL-kalenderdag),
#                "electric_heating_kwh", "electric_dhw_kwh",
#                "electric_cooling_kwh", "heat_heating_kwh",
#                "heat_dhw_kwh", "heat_cooling_kwh"}]}          # 1..31 dagen
#
# Bron: myPyllant (signalkraft). Per device en per stand een sensor in Wh
# waarvan de state het lopende totaal van VANDAAG is (reset om middernacht,
# `last_reset` = begin van de dag). Hooguit elk uur ververst, ± 1,5 uur
# vertraging. De warmte is een schatting van de warmtepomp zelf.
#
# De server houdt per veld het maximum aan, dus herhaald pushen is veilig en
# een te vroeg binnengekomen reset overschrijft niets.

DAILY_SOURCE_MYVAILLANT = "myvaillant"
NL_TZ = ZoneInfo("Europe/Amsterdam")

DAILY_FIELDS = (
    "electric_heating_kwh",
    "electric_dhw_kwh",
    "electric_cooling_kwh",
    "heat_heating_kwh",
    "heat_dhw_kwh",
    "heat_cooling_kwh",
)
# Grenzen per veld per dag uit de servervalidatie; daarbuiten is het een 422
# op de hele request. Zo'n veld laten we weg (zelfde keuze als TEMP_LIMITS).
DAILY_ELECTRIC_MAX_KWH = 500.0
DAILY_HEAT_MAX_KWH = 2500.0
DAILY_MAX_DAYS = 31
# Server weigert een `date` ouder dan 400 dagen.
DAILY_MAX_AGE_DAYS = 400
# Wat de push onthoudt: vandaag en gisteren. Meer is niet nodig (de bron loopt
# hooguit ± 1,5 uur achter) en houdt het geheugen klein.
DAILY_KEEP_DAYS = 2
# `last_reset` hoort precies op middernacht (NL) te staan. Staat hij er net
# vóór (bijv. 23:00 lokale tijd door een tijdzonefout bij de bron), dan
# bedoelt hij toch de dag die daarna begint. Een begin-van-de-dag ligt nooit
# midden op een dag, dus deze marge kan geen goede waarde verschuiven.
DAILY_RESET_TOLERANCE = timedelta(hours=2)


def daily_limit(field: str) -> float:
    return DAILY_ELECTRIC_MAX_KWH if field.startswith("electric_") else DAILY_HEAT_MAX_KWH


def has_push_source(power_entity: Any, daily: dict[str, Any]) -> bool:
    """Heeft een aangezette warmtepomp iets om te pushen?

    De metingen per kwartier hebben het elektrisch vermogen nodig, de
    dagcijfers van de fabrikant (myVAILLANT) niet. Wie alleen myPyllant heeft,
    zonder EEBUS of andere vermogenssensor, kan dus met alleen dagcijfers toe.
    Geen van beide = de warmtepomp staat aan maar er gaat niets de deur uit.
    """
    if power_entity:
        return True
    return any(bool(ids) for ids in (daily or {}).values())


def is_energy_unit(unit: str | None) -> bool:
    """Wh/kWh/MWh (ook uitgeschreven). Voor de validatie van de dag-sensoren."""
    return (unit or "").strip().lower() in _ENERGY_FACTORS


def _parse_dt(value: Any) -> datetime | None:
    """datetime of ISO-8601-tekst → tijdzonebewuste datetime. Naïef = NL-tijd."""
    if isinstance(value, datetime):
        ts = value
    elif isinstance(value, str) and value.strip():
        try:
            ts = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=NL_TZ)
    return ts


def daily_date(last_reset: Any, last_updated: Any = None) -> date | None:
    """De NL-kalenderdag waar het lopende dagtotaal bij hoort.

    Uit `last_reset` (begin van de dag), níet uit "nu": vlak na middernacht
    staat er soms nog het totaal van gisteren, met de `last_reset` van
    gisteren. Zonder (leesbare) `last_reset` de dag van `last_updated`.
    """
    reset = _parse_dt(last_reset)
    if reset is not None:
        return (reset.astimezone(NL_TZ) + DAILY_RESET_TOLERANCE).date()
    updated = _parse_dt(last_updated)
    if updated is not None:
        return updated.astimezone(NL_TZ).date()
    return None


def read_daily(
    state: Any, unit: str | None, last_reset: Any, last_updated: Any = None
) -> tuple[date, float] | None:
    """Eén dag-sensor → (NL-dag, kWh), of None als er niets bruikbaars is.

    Anders dan `energy_kwh` is een eenheid hier verplicht: myPyllant levert
    Wh, en een Wh-waarde als kWh lezen geeft een 1000× te hoog dagtotaal dat
    nog binnen de grenzen kan vallen. Liever niets dan dat.
    """
    if not is_energy_unit(unit):
        return None
    kwh = energy_kwh(state, unit)
    if kwh is None:
        return None
    day = daily_date(last_reset, last_updated)
    if day is None:
        return None
    return day, kwh


def build_days(
    observations: Iterable[tuple[str, date, float]],
    today: date,
) -> list[dict[str, Any]]:
    """(veld, dag, kWh)-waarnemingen → `days` voor de payload.

    Per (dag, veld) opgeteld: zo komen de buitenunit en een hydraulisch
    station met elk een eigen "Consumed Electrical Energy" samen in één
    getal, maar alleen als ze bij dezelfde dag horen. Een veld buiten de
    grenzen gaat niet mee, een dag zonder velden ook niet. Geen dagen in de
    toekomst of ouder dan 400 dagen; hooguit de 31 nieuwste.
    """
    sums: dict[date, dict[str, float]] = {}
    oldest = today - timedelta(days=DAILY_MAX_AGE_DAYS)
    for field, day, kwh in observations:
        if field not in DAILY_FIELDS or not isinstance(day, date):
            continue
        if day > today or day < oldest:
            continue
        value = _to_float(kwh)
        if value is None or value < 0:
            continue
        per_day = sums.setdefault(day, {})
        per_day[field] = per_day.get(field, 0.0) + value

    days: list[dict[str, Any]] = []
    for day in sorted(sums):
        item: dict[str, Any] = {"date": day.isoformat()}
        for field in DAILY_FIELDS:
            if field not in sums[day]:
                continue
            value = round(sums[day][field], 3)
            if 0 <= value <= daily_limit(field):
                item[field] = value
        if len(item) > 1:
            days.append(item)
    return days[-DAILY_MAX_DAYS:]


def build_daily_payload(
    meta: dict[str, Any], days: list[dict[str, Any]], source: str = DAILY_SOURCE_MYVAILLANT
) -> dict[str, Any]:
    return {"heat_pump": meta, "source": source, "days": days[-DAILY_MAX_DAYS:]}


class DailyTracker:
    """Onthoudt per (veld, sensor) het hoogste dagtotaal van vandaag en gisteren.

    Waarom niet gewoon de huidige states pushen: na middernacht staat de ene
    sensor al op vandaag en de andere nog op gisteren, en wie al gereset is
    weet z'n totaal van gisteren niet meer. Dit geheugen houdt dat vast, zodat
    gisteren na middernacht nog één keer compleet mee kan.

    Per dag het máximum (zoals de server): een dagtotaal loopt alleen op, een
    lagere waarde op dezelfde dag is een reset die te vroeg komt.
    Begrensd: hooguit `keep_days` dagen per gekozen sensor.
    """

    def __init__(self, keep_days: int = DAILY_KEEP_DAYS) -> None:
        self._keep_days = max(1, keep_days)
        self._values: dict[tuple[str, str], dict[date, float]] = {}
        self._dirty: set[date] = set()
        self._today: date | None = None

    def _in_window(self, day: date, today: date) -> bool:
        return today - timedelta(days=self._keep_days - 1) <= day <= today

    def roll(self, today: date) -> None:
        """Nieuwe dag: gisteren nog één keer pushen en oude dagen vergeten."""
        if self._today is not None and today > self._today:
            yesterday = today - timedelta(days=1)
            if self._has(yesterday):
                self._dirty.add(yesterday)
        if self._today is None or today > self._today:
            self._today = today
        for per_day in self._values.values():
            for day in [d for d in per_day if not self._in_window(d, today)]:
                del per_day[day]
        self._dirty = {d for d in self._dirty if self._in_window(d, today)}

    def _has(self, day: date) -> bool:
        return any(day in per_day for per_day in self._values.values())

    def observe(self, field: str, entity_id: str, day: date, kwh: float, today: date) -> bool:
        """Sla een waarneming op. True = nieuw of hoger, dus de dag moet mee."""
        if field not in DAILY_FIELDS or not self._in_window(day, today):
            return False
        per_day = self._values.setdefault((field, entity_id), {})
        old = per_day.get(day)
        if old is not None and kwh <= old:
            return False
        per_day[day] = kwh
        self._dirty.add(day)
        return True

    def mark_all_dirty(self, today: date) -> None:
        """Vangnet (elk uur): alles wat we weten nog eens sturen."""
        for per_day in self._values.values():
            self._dirty.update(d for d in per_day if self._in_window(d, today))

    def mark_dirty(self, days: Iterable[date]) -> None:
        """Zet dagen terug na een mislukte push."""
        self._dirty.update(days)

    @property
    def has_dirty(self) -> bool:
        return bool(self._dirty)

    def take_dirty(self) -> list[date]:
        """De te pushen dagen, en ze meteen als verstuurd markeren.

        Mislukt de push, dan zet de aanroeper ze terug met `mark_dirty`. Zo
        gaat een waarneming die binnenkomt terwijl de push loopt niet verloren.
        """
        days = sorted(self._dirty)
        self._dirty.clear()
        return days

    def build(self, days: Iterable[date], today: date) -> list[dict[str, Any]]:
        wanted = set(days)
        observations = [
            (field, day, kwh)
            for (field, _entity), per_day in self._values.items()
            for day, kwh in per_day.items()
            if day in wanted
        ]
        return build_days(observations, today)


# Auto-detectie myPyllant. De unique_id bevat geen energietype
# (`mypyllant_{system}_{device}_{da}_{de}`), dus herkennen we de sensoren aan
# het einde van de entity_id of van de oorspronkelijke naam
# ("{home} Device {n} {model} Consumed Electrical Energy Heating").
# "Earned Environment Energy …" hebben we niet nodig.
MYPYLLANT_PLATFORM = "mypyllant"
MYPYLLANT_SUFFIXES: dict[str, str] = {
    "consumed_electrical_energy_heating": "electric_heating_kwh",
    "consumed_electrical_energy_domestic_hot_water": "electric_dhw_kwh",
    "consumed_electrical_energy_cooling": "electric_cooling_kwh",
    "heat_generated_heating": "heat_heating_kwh",
    "heat_generated_domestic_hot_water": "heat_dhw_kwh",
    "heat_generated_cooling": "heat_cooling_kwh",
}


def _slug(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")


def _mypyllant_field(entity_id: str, original_name: Any) -> str | None:
    object_id = entity_id.split(".", 1)[1] if "." in entity_id else ""
    for candidate in (_slug(object_id), _slug(original_name)):
        if not candidate:
            continue
        for suffix, field in MYPYLLANT_SUFFIXES.items():
            if candidate == suffix or candidate.endswith("_" + suffix):
                return field
    return None


def detect_mypyllant(entities: Iterable[dict[str, Any]]) -> dict[str, list[str]]:
    """Stel de dag-sensoren van myPyllant voor: {veld: [entity_id, …]}.

    `entities`: dicts met `entity_id`, `platform`, optioneel `original_name`
    en `disabled`. Alle devices tellen mee (buitenunit én hydraulisch
    station): de push telt ze per veld op. Leeg dict = niets gevonden.
    """
    found: dict[str, list[str]] = {}
    for ent in sorted(entities, key=lambda e: str(e.get("entity_id") or "")):
        if ent.get("platform") != MYPYLLANT_PLATFORM or ent.get("disabled"):
            continue
        entity_id = str(ent.get("entity_id") or "")
        if not entity_id.startswith("sensor."):
            continue
        field = _mypyllant_field(entity_id, ent.get("original_name"))
        if field is None:
            continue
        ids = found.setdefault(field, [])
        if entity_id not in ids:
            ids.append(entity_id)
    return {field: found[field] for field in DAILY_FIELDS if field in found}
