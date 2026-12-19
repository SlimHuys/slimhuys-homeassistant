"""Config flow voor SlimHuys."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import SlimHuysApiError, SlimHuysAuthError, SlimHuysClient
from .const import (
    CONF_API_KEY,
    CONF_APPLIANCES,
    CONF_BASE_URL,
    CONF_BATTERY_BRAND,
    CONF_BATTERY_CAPACITY,
    CONF_BATTERY_CHARGE_POWER,
    CONF_BATTERY_CHARGED_TOTAL,
    CONF_BATTERY_DISCHARGE_POWER,
    CONF_BATTERY_DISCHARGED_TOTAL,
    CONF_BATTERY_ENABLED,
    CONF_BATTERY_EXTERNAL_ID,
    CONF_BATTERY_INTERVAL,
    CONF_BATTERY_INVERT_POWER,
    CONF_BATTERY_MODE,
    CONF_BATTERY_MODEL,
    CONF_BATTERY_NAME,
    CONF_BATTERY_POWER,
    CONF_BATTERY_PV_POWER,
    CONF_BATTERY_SOC,
    CONF_BATTERY_TEMP,
    CONF_P1_CONSUMPTION,
    CONF_P1_CONSUMPTION_T2,
    CONF_P1_CURRENT_L1,
    CONF_P1_CURRENT_L2,
    CONF_P1_CURRENT_L3,
    CONF_P1_DELIVERY,
    CONF_P1_DELIVERY_T2,
    CONF_P1_ENABLED,
    CONF_P1_GAS,
    CONF_P1_INTERVAL,
    CONF_P1_MODE,
    CONF_P1_POWER,
    CONF_P1_POWER_L1,
    CONF_P1_POWER_L2,
    CONF_P1_POWER_L3,
    CONF_P1_POWER_RETURNED,
    CONF_P1_POWER_RETURNED_L1,
    CONF_P1_POWER_RETURNED_L2,
    CONF_P1_POWER_RETURNED_L3,
    CONF_P1_VOLTAGE_L1,
    CONF_P1_VOLTAGE_L2,
    CONF_P1_VOLTAGE_L3,
    CONF_PULL_POLL_FALLBACK,
    CONF_PULL_PROBE_AT_SETUP,
    CONF_CHARGER_BRAND,
    CONF_CHARGER_ENABLED,
    CONF_CHARGER_EXTERNAL_ID,
    CONF_CHARGER_INTERVAL,
    CONF_CHARGER_MAX_CURRENT,
    CONF_CHARGER_NAME,
    CONF_CHARGER_PHASES,
    CONF_CHARGER_PLUGGED,
    CONF_CHARGER_POWER,
    CONF_CHARGER_SESSION,
    CONF_CHARGER_STATUS,
    CONF_CHARGER_TOTAL,
    CONF_HEATPUMP_BOILER,
    CONF_HEATPUMP_BRAND,
    CONF_HEATPUMP_DHW_TEMP,
    CONF_HEATPUMP_ELECTRIC_TOTAL,
    CONF_HEATPUMP_ENABLED,
    CONF_HEATPUMP_EXTERNAL_ID,
    CONF_HEATPUMP_FLOW_TEMP,
    CONF_HEATPUMP_HEAT_POWER,
    CONF_HEATPUMP_HEAT_TOTAL,
    CONF_HEATPUMP_KIND,
    CONF_HEATPUMP_MODE,
    CONF_HEATPUMP_MODEL,
    CONF_HEATPUMP_NAME,
    CONF_HEATPUMP_OUTDOOR_TEMP,
    CONF_HEATPUMP_POWER,
    CONF_HEATPUMP_RATED_POWER,
    CONF_HEATPUMP_RETURN_TEMP,
    CONF_HEATPUMP_ROOM_SETPOINT,
    CONF_HEATPUMP_ROOM_TEMP,
    HEATPUMP_DAILY_FIELDS,
    CONF_SOLAR_CAPACITY,
    CONF_SOLAR_ENABLED,
    CONF_SOLAR_EXTERNAL_ID,
    CONF_SOLAR_INTERVAL,
    CONF_SOLAR_NAME,
    CONF_SOLAR_POWER,
    CONF_SOLAR_TOTAL,
    CONF_SUPPLIER,
    DEFAULT_BASE_URL,
    DEFAULT_BATTERY_INTERVAL,
    DEFAULT_P1_INTERVAL,
    DEFAULT_PULL_POLL_FALLBACK,
    DEFAULT_PULL_PROBE_AT_SETUP,
    DEFAULT_CHARGER_INTERVAL,
    DEFAULT_CHARGER_PHASES,
    DEFAULT_SOLAR_INTERVAL,
    ENERGY_UNITS,
    DEFAULT_SUPPLIER,
    DOMAIN,
    MAX_BATTERY_INTERVAL,
    MAX_P1_INTERVAL,
    MAX_CHARGER_INTERVAL,
    MAX_SOLAR_INTERVAL,
    MIN_BATTERY_INTERVAL,
    MIN_P1_INTERVAL,
    MIN_CHARGER_INTERVAL,
    MIN_SOLAR_INTERVAL,
    P1_MODE_NONE,
    P1_MODE_PULL,
    P1_MODE_PUSH,
)

from .heatpump import (
    KIND_FULL,
    KIND_HYBRID,
    KINDS as HEATPUMP_KINDS,
    RATED_POWER_MAX_KW,
    RATED_POWER_MIN_KW,
    detect_eebus,
    detect_mypyllant,
    has_push_source,
    is_energy_unit,
)
from .p1_sensors import detect_dsmr_sensors, pick_register
from .security import is_secure_base_url

_LOGGER = logging.getLogger(__name__)


def _own_entity_ids(hass) -> set[str]:
    """Entiteiten van deze integratie zelf (prijzen, dagcijfers, pull-P1).

    Die horen nooit als bron in de P1-push: data van SlimHuys terugsturen naar
    SlimHuys is een kringloop (zie `p1_push.drop_own_entities`).
    """
    return {
        e.entity_id for e in er.async_get(hass).entities.values()
        if e.platform == DOMAIN
    }


def _p1_candidate_states(hass) -> list:
    """Sensor-states die als bron in aanmerking komen: alles behalve de eigen."""
    own = _own_entity_ids(hass)
    return [s for s in hass.states.async_all("sensor") if s.entity_id not in own]


def _without_own(hass, values: dict | None) -> tuple[dict, list[str]]:
    """(voorinvulling zonder eigen SlimHuys-sensoren, uitsluitlijst).

    Voor de stappen met een `EntitySelector` (batterij, zon, laadpaal,
    warmtepomp, apparaten): de uitsluitlijst gaat naar `exclude_entities`, en
    een eerder gekozen eigen sensor komt niet meer voorgevuld terug. Blijft
    zo'n oude keuze toch in de opties staan, dan slaat de push hem over
    (`_source_getter` in `__init__.py`).
    """
    own = _own_entity_ids(hass)
    cleaned: dict = {}
    for key, value in (values or {}).items():
        if isinstance(value, str) and value in own:
            continue
        if isinstance(value, list):
            value = [v for v in value if v not in own]
        cleaned[key] = value
    return cleaned, sorted(own)


def _detect_dsmr_sensors(hass) -> dict[str, list[str]]:
    """Naam-patroon-suggesties voor de drie defaults in de dropdowns."""
    return detect_dsmr_sensors(s.entity_id for s in _p1_candidate_states(hass))


def _energy_sensors(hass) -> list[str]:
    """Sensors met unit kWh — voor cumulatief verbruik / teruglevering."""
    out = []
    for state in _p1_candidate_states(hass):
        unit = (state.attributes.get("unit_of_measurement") or "").lower()
        if unit == "kwh":
            out.append(state.entity_id)
    return sorted(out)


def _power_sensors(hass) -> list[str]:
    """Sensors met unit W / kW — voor huidig vermogen."""
    out = []
    for state in _p1_candidate_states(hass):
        unit = (state.attributes.get("unit_of_measurement") or "").lower()
        device_class = (state.attributes.get("device_class") or "").lower()
        if unit in ("w", "kw") or device_class == "power":
            out.append(state.entity_id)
    return sorted(out)


def _voltage_sensors(hass) -> list[str]:
    """Sensors met unit V — voor 3-fase voltage-meting."""
    out = []
    for state in _p1_candidate_states(hass):
        unit = (state.attributes.get("unit_of_measurement") or "").lower()
        device_class = (state.attributes.get("device_class") or "").lower()
        if unit == "v" or device_class == "voltage":
            out.append(state.entity_id)
    return sorted(out)


def _current_sensors(hass) -> list[str]:
    """Sensors met unit A — voor 3-fase stroom-meting."""
    out = []
    for state in _p1_candidate_states(hass):
        unit = (state.attributes.get("unit_of_measurement") or "").lower()
        device_class = (state.attributes.get("device_class") or "").lower()
        if unit == "a" or device_class == "current":
            out.append(state.entity_id)
    return sorted(out)


def _gas_sensors(hass) -> list[str]:
    """Sensors met unit m³ of device_class=gas — DSMR-gas-aansluiting.

    Een watermeter meet óók in m³ (HomeWizard, DSMR-M-Bus). Die valt eruit op
    device_class, anders telt SlimHuys je waterverbruik als gas.
    """
    out = []
    for state in _p1_candidate_states(hass):
        unit = (state.attributes.get("unit_of_measurement") or "").lower()
        device_class = (state.attributes.get("device_class") or "").lower()
        if device_class == "water":
            continue
        if unit in ("m³", "m3") or device_class == "gas":
            out.append(state.entity_id)
    return sorted(out)


def _with_configured(choices: dict[str, str], *values: Any) -> dict[str, str]:
    """Zet al ingestelde entity-ids sowieso in de keuzelijst.

    De lijsten hierboven komen uit `hass.states` en filteren op unit; een
    sensor die op dat moment `unavailable` is publiceert geen unit en valt er
    dan uit. Zonder deze aanvulling toont de OptionsFlow zo'n veld leeg — en
    sinds leeg óók echt leegmaken betekent (zie `_cleared`), zou wie alleen
    even het interval kwam bijstellen zijn keuze kwijtraken.
    """
    out = dict(choices)
    for value in values:
        if isinstance(value, str) and value and value not in out:
            out[value] = value
    return out


def _suggest_phase(candidates: list[str], phase: str) -> str | None:
    """Pak eerste sensor met '_l1' / '_l2' / '_l3' in de naam."""
    needle = f"_l{phase}"
    return next((s for s in candidates if needle in s.lower()), None)


def _suggest_gas(candidates: list[str]) -> str | None:
    """Alleen een sensor met 'gas' in de naam voorstellen.

    Geen terugval op de eerste m³-sensor: in een all-electric huis is dat een
    watermeter of iets anders zonder device_class, en een vooringevuld veld
    wordt bij de setup makkelijk doorgeklikt.
    """
    return next((s for s in candidates if "gas" in s.lower()), None)


def _suggest_power_returned(candidates: list[str]) -> str | None:
    """Pak de totaal-teruglevering, niet een fase-variant.

    DSMR noemt dit 'delivery' (wat je aan het net levert); HomeWizard en
    Tibber gebruiken 'export' of 'teruglevering'.
    """
    needles = ("delivery", "teruglevering", "returned", "export")
    return next(
        (
            s for s in candidates
            if any(n in s.lower() for n in needles)
            and not any(f"_l{p}" in s.lower() for p in "123")
        ),
        None,
    )


def _optional_sensor(key: str, value: str | None):
    """Optioneel sensorveld met voorinvulling die leeg te maken is.

    `suggested_value` i.p.v. `default`: wist de gebruiker het veld, dan
    stuurt de frontend de sleutel niet mee en zou een `default` de oude
    sensor er stilletjes weer in zetten.
    """
    if not value:
        return vol.Optional(key)
    return vol.Optional(key, description={"suggested_value": value})


def _add_optional_phase_fields(
    schema_dict: dict,
    voltage_choices: dict, current_choices: dict, power_choices: dict, gas_choices: dict,
    voltage_sensors: list, current_sensors: list, power_sensors: list, gas_sensors: list,
    *, defaults: dict | None = None, suggest: bool = True,
) -> list[str]:
    """Voegt de optionele 3-fase-, teruglevering- en gas-dropdowns toe.

    Gedeeld tussen Config- en OptionsFlow. `defaults` staat toe om bestaande
    waarden uit een bewaarde entry voor te selecteren — als er geen `defaults`
    zijn (= eerste setup), suggereert de helper sensors waarvan de naam '_l1' /
    '_l2' / '_l3' / 'gas' bevat.

    `suggest=False` zet die naam-suggesties uit. De OptionsFlow gebruikt dat:
    daar betekent "geen waarde" dat de gebruiker het veld bewust leeg heeft
    gelaten of net leeggemaakt, en een suggestie zou de keuze die 'ie zojuist
    wiste bij de volgende ronde gewoon weer invullen.

    Returnt de sleutels die daadwerkelijk in het formulier staan — de aanroeper
    weet zo welke velden 'ie bij het opslaan mag wissen.
    """
    defaults = defaults or {}
    added: list[str] = []

    def _safe_default(value, choices):
        return value if value in choices else vol.UNDEFINED

    def _optional(key, value):
        # `suggested_value` i.p.v. `default`, zelfde reden als bij batterij en
        # zon: wist de gebruiker het veld (kruisje of "—"), dan stuurt de
        # frontend de sleutel niet mee en zou een `default` de oude sensor
        # er stilletjes weer in zetten.
        if value is vol.UNDEFINED:
            return vol.Optional(key)
        return vol.Optional(key, description={"suggested_value": value})

    def _value_for(key, candidates_by_phase, fallback_suggester=None):
        if key in defaults:
            return _safe_default(defaults[key], _choices_for(key))
        if not suggest:
            return vol.UNDEFINED
        # Suggest from sensor names op basis van phase-indicator.
        suggested = fallback_suggester() if fallback_suggester else None
        return suggested or vol.UNDEFINED

    def _choices_for(key):
        if key in (CONF_P1_VOLTAGE_L1, CONF_P1_VOLTAGE_L2, CONF_P1_VOLTAGE_L3):
            return voltage_choices
        if key in (CONF_P1_CURRENT_L1, CONF_P1_CURRENT_L2, CONF_P1_CURRENT_L3):
            return current_choices
        if key in (CONF_P1_POWER_L1, CONF_P1_POWER_L2, CONF_P1_POWER_L3,
                   CONF_P1_POWER_RETURNED_L1, CONF_P1_POWER_RETURNED_L2, CONF_P1_POWER_RETURNED_L3,
                   CONF_P1_POWER_RETURNED):
            return power_choices
        if key == CONF_P1_GAS:
            return gas_choices
        return {}

    field_specs = [
        (CONF_P1_VOLTAGE_L1, voltage_sensors, "1"),
        (CONF_P1_VOLTAGE_L2, voltage_sensors, "2"),
        (CONF_P1_VOLTAGE_L3, voltage_sensors, "3"),
        (CONF_P1_CURRENT_L1, current_sensors, "1"),
        (CONF_P1_CURRENT_L2, current_sensors, "2"),
        (CONF_P1_CURRENT_L3, current_sensors, "3"),
        (CONF_P1_POWER_L1, power_sensors, "1"),
        (CONF_P1_POWER_L2, power_sensors, "2"),
        (CONF_P1_POWER_L3, power_sensors, "3"),
        (CONF_P1_POWER_RETURNED_L1, power_sensors, "1"),
        (CONF_P1_POWER_RETURNED_L2, power_sensors, "2"),
        (CONF_P1_POWER_RETURNED_L3, power_sensors, "3"),
    ]
    for key, candidates, phase in field_specs:
        choices = _choices_for(key)
        if not choices:
            continue
        value = _value_for(key, candidates, lambda c=candidates, p=phase: _suggest_phase(c, p))
        schema_dict[_optional(key, value)] = vol.In({**choices, "": "—"})
        added.append(key)

    if power_choices:
        value = _value_for(
            CONF_P1_POWER_RETURNED, power_sensors,
            lambda c=power_sensors: _suggest_power_returned(c),
        )
        schema_dict[_optional(CONF_P1_POWER_RETURNED, value)] = vol.In(
            {**power_choices, "": "—"}
        )
        added.append(CONF_P1_POWER_RETURNED)

    if gas_choices:
        value = _value_for(CONF_P1_GAS, gas_sensors, lambda c=gas_sensors: _suggest_gas(c))
        schema_dict[_optional(CONF_P1_GAS, value)] = vol.In({**gas_choices, "": "—"})
        added.append(CONF_P1_GAS)

    return added



# ---------- Thuisbatterij ----------

# Alle batterij-velden waarvan de waarde een entity-id is. Gedeeld door
# Config- en OptionsFlow zodat de twee niet uit elkaar kunnen lopen.
BATTERY_ENTITY_FIELDS = (
    CONF_BATTERY_SOC,
    CONF_BATTERY_POWER,
    CONF_BATTERY_CHARGE_POWER,
    CONF_BATTERY_DISCHARGE_POWER,
    CONF_BATTERY_CHARGED_TOTAL,
    CONF_BATTERY_DISCHARGED_TOTAL,
    CONF_BATTERY_MODE,
    CONF_BATTERY_TEMP,
    CONF_BATTERY_PV_POWER,
)

BATTERY_TEXT_FIELDS = (
    CONF_BATTERY_NAME,
    CONF_BATTERY_BRAND,
    CONF_BATTERY_MODEL,
    CONF_BATTERY_EXTERNAL_ID,
)


# Naam-hints voor een SoC-sensor die géén device_class draagt. Bewust ruim:
# een vals-positief kost een extra (optioneel) scherm, een vals-negatief maakt
# de stap onbereikbaar voor wie 'm juist nodig heeft.
_SOC_NAME_HINTS = ("battery", "batterij", "accu", "soc", "state_of_charge", "charge")


def _has_battery_candidates(hass) -> bool:
    """Is er iets dat op een thuisbatterij lijkt? Zo nee, stap overslaan.

    Een `%`-sensor met `device_class: battery`, óf een `%`-sensor waarvan de
    naam naar een batterij wijst. Die tweede tak is er omdat lang niet elke
    batterij-integratie een device_class zet: een Marstek via een RS485-bridge
    publiceert `sensor.…_battery_state_of_charge` met alléén
    `unit_of_measurement: %`, en die viel op de strengere check buiten de boot.

    Eigen SlimHuys-sensoren tellen niet mee: in pull-modus maakt de integratie
    zelf batterijsensoren aan, en die horen niet terug in de push.
    """
    for state in _p1_candidate_states(hass):
        unit = (state.attributes.get("unit_of_measurement") or "").lower()
        if unit != "%":
            continue
        device_class = (state.attributes.get("device_class") or "").lower()
        if device_class == "battery":
            return True
        haystack = f"{state.entity_id} {state.attributes.get('friendly_name') or ''}".lower()
        if any(hint in haystack for hint in _SOC_NAME_HINTS):
            return True
    return False


def _battery_schema(defaults: dict | None = None, exclude: list[str] | None = None) -> dict:
    """Schema-dict voor de batterij-stap.

    Bewust `EntitySelector` in plaats van de `vol.In`-dropdowns die de
    P1-stap gebruikt: die bouwen hun keuzelijst uit `hass.states`, en een
    entity die tijdens setup `unavailable` is staat er dan niet in. Precies
    het geval bij een omvormer die 's nachts slaapt of een cloud-integratie
    die nog niet gepold heeft.
    """
    defaults = defaults or {}

    def _prefill(key):
        # `description.suggested_value` i.p.v. `default`: laat het veld leeg
        # als er niets bewaard is, en laat de gebruiker een bestaande keuze
        # wissen door 'm leeg te maken (een `default` zou 'm terugzetten).
        value = defaults.get(key)
        return {"suggested_value": value} if value else {}

    def _entity(key, **cfg):
        return (
            vol.Optional(key, description=_prefill(key)),
            EntitySelector(EntitySelectorConfig(exclude_entities=exclude or [], **cfg)),
        )

    schema: dict = {
        vol.Required(
            CONF_BATTERY_ENABLED,
            default=bool(defaults.get(CONF_BATTERY_ENABLED, False)),
        ): bool,
    }
    # Alleen op domein filteren, bewust niet op device_class. Omvormer- en
    # bridge-integraties zetten die lang niet altijd: de Marstek-SoC via een
    # LilyGO-RS485-bridge heeft alleen `unit_of_measurement: %`, en met een
    # `device_class: battery`-filter is 'ie domweg niet te kiezen. Een langere
    # (doorzoekbare) lijst is beter dan een sensor die je niet kúnt aanwijzen;
    # de push leest de waarde toch zelf uit en valideert 'm daar.
    for key, selector in [
        _entity(CONF_BATTERY_SOC, domain="sensor"),
        _entity(CONF_BATTERY_POWER, domain="sensor"),
        _entity(CONF_BATTERY_CHARGE_POWER, domain="sensor"),
        _entity(CONF_BATTERY_DISCHARGE_POWER, domain="sensor"),
        _entity(CONF_BATTERY_CHARGED_TOTAL, domain="sensor"),
        _entity(CONF_BATTERY_DISCHARGED_TOTAL, domain="sensor"),
        _entity(CONF_BATTERY_TEMP, domain="sensor"),
        _entity(CONF_BATTERY_PV_POWER, domain="sensor"),
        _entity(CONF_BATTERY_MODE, domain=["sensor", "select"]),
    ]:
        schema[key] = selector

    schema[vol.Required(
        CONF_BATTERY_INVERT_POWER,
        default=bool(defaults.get(CONF_BATTERY_INVERT_POWER, False)),
    )] = bool
    schema[vol.Optional(
        CONF_BATTERY_INTERVAL,
        default=max(MIN_BATTERY_INTERVAL, min(MAX_BATTERY_INTERVAL, int(
            defaults.get(CONF_BATTERY_INTERVAL, DEFAULT_BATTERY_INTERVAL)
        ))),
    )] = vol.All(vol.Coerce(int), vol.Range(min=MIN_BATTERY_INTERVAL, max=MAX_BATTERY_INTERVAL))

    for key in BATTERY_TEXT_FIELDS:
        value = defaults.get(key)
        schema[vol.Optional(
            key, description={"suggested_value": value} if value else {}
        )] = str
    capacity = defaults.get(CONF_BATTERY_CAPACITY)
    schema[vol.Optional(
        CONF_BATTERY_CAPACITY,
        description={"suggested_value": capacity} if capacity else {},
    )] = vol.All(vol.Coerce(float), vol.Range(min=0, max=1000))
    return schema


def _validate_battery(user_input: dict) -> tuple[dict, dict]:
    """→ (opgeschoonde config, errors). Leeg dict aan config = uitgeschakeld."""
    if not user_input.get(CONF_BATTERY_ENABLED):
        # Uitgeschakeld: bewaar de vlag, gooi de rest niet weg — wie 'm later
        # weer aanzet vindt zijn entity-keuzes terug.
        cleaned = {k: v for k, v in user_input.items() if v not in ("", None)}
        cleaned[CONF_BATTERY_ENABLED] = False
        return cleaned, {}

    errors: dict[str, str] = {}
    if not user_input.get(CONF_BATTERY_SOC):
        errors[CONF_BATTERY_SOC] = "battery_soc_required"
    has_signed = bool(user_input.get(CONF_BATTERY_POWER))
    has_split = bool(
        user_input.get(CONF_BATTERY_CHARGE_POWER)
        or user_input.get(CONF_BATTERY_DISCHARGE_POWER)
    )
    if not (has_signed or has_split):
        errors[CONF_BATTERY_POWER] = "battery_power_required"
    if errors:
        return {}, errors

    cleaned = {k: v for k, v in user_input.items() if v not in ("", None)}
    cleaned[CONF_BATTERY_ENABLED] = True
    return cleaned, {}


# ---------- Zonnepanelen ----------

SOLAR_ENTITY_FIELDS = (
    CONF_SOLAR_POWER,
    CONF_SOLAR_TOTAL,
)

SOLAR_TEXT_FIELDS = (
    CONF_SOLAR_NAME,
    CONF_SOLAR_EXTERNAL_ID,
)

# Geen kandidaat-check voor zonnepanelen: de stap wordt altijd getoond.
#
# Er bestaat geen `device_class` die "dit is opwek" betekent, dus de vorige
# versie viel terug op naam-hints ("solar", "pv", "omvormer", …). Die missen
# elke omvormer die alleen z'n merknaam voert — een Huawei publiceert
# `sensor.huawei_sun2000_active_power` / `..._e_total`, en daar zit geen
# enkele hint in. Zo'n vals-negatief maakt de stap ónbereikbaar: er is geen
# knop om 'm alsnog op te roepen. Dat weegt niet op tegen de winst van een
# scherm minder, want de stap staat standaard uit en is met één klik voorbij.


def _solar_schema(defaults: dict | None = None, exclude: list[str] | None = None) -> dict:
    """Schema-dict voor de zonnepanelen-stap. Zelfde opzet als _battery_schema."""
    defaults = defaults or {}

    def _prefill(key):
        value = defaults.get(key)
        return {"suggested_value": value} if value else {}

    schema: dict = {
        vol.Required(
            CONF_SOLAR_ENABLED,
            default=bool(defaults.get(CONF_SOLAR_ENABLED, False)),
        ): bool,
    }
    for key in SOLAR_ENTITY_FIELDS:
        schema[vol.Optional(key, description=_prefill(key))] = EntitySelector(
            EntitySelectorConfig(domain="sensor", exclude_entities=exclude or [])
        )
    schema[vol.Optional(
        CONF_SOLAR_INTERVAL,
        default=max(MIN_SOLAR_INTERVAL, min(MAX_SOLAR_INTERVAL, int(
            defaults.get(CONF_SOLAR_INTERVAL, DEFAULT_SOLAR_INTERVAL)
        ))),
    )] = vol.All(vol.Coerce(int), vol.Range(min=MIN_SOLAR_INTERVAL, max=MAX_SOLAR_INTERVAL))

    for key in SOLAR_TEXT_FIELDS:
        value = defaults.get(key)
        schema[vol.Optional(
            key, description={"suggested_value": value} if value else {}
        )] = str
    capacity = defaults.get(CONF_SOLAR_CAPACITY)
    schema[vol.Optional(
        CONF_SOLAR_CAPACITY,
        description={"suggested_value": capacity} if capacity else {},
    )] = vol.All(vol.Coerce(float), vol.Range(min=0, max=200))
    return schema


def _validate_solar(user_input: dict) -> tuple[dict, dict]:
    """→ (opgeschoonde config, errors). Leeg dict aan config = uitgeschakeld."""
    if not user_input.get(CONF_SOLAR_ENABLED):
        # Zelfde als bij de batterij: bewaar de vlag, gooi de entity-keuzes
        # niet weg — wie 'm later weer aanzet vindt ze terug.
        cleaned = {k: v for k, v in user_input.items() if v not in ("", None)}
        cleaned[CONF_SOLAR_ENABLED] = False
        return cleaned, {}

    errors: dict[str, str] = {}
    # Minstens één meetwaarde: de API weigert een reading zonder allebei.
    # Vermogen heeft de voorkeur (dan kan de API integreren én de piek
    # bepalen), maar een huis met alleen een kWh-teller is ook bruikbaar.
    if not (user_input.get(CONF_SOLAR_POWER) or user_input.get(CONF_SOLAR_TOTAL)):
        errors[CONF_SOLAR_POWER] = "solar_source_required"
    if errors:
        return {}, errors

    cleaned = {k: v for k, v in user_input.items() if v not in ("", None)}
    cleaned[CONF_SOLAR_ENABLED] = True
    return cleaned, {}


def _solar_unit_errors(hass, data: dict) -> dict[str, str]:
    """Vermogen en teller omgewisseld of dubbel gekozen.

    De selector filtert bewust niet op device_class (zie hierboven), dus een
    dagopbrengst-sensor past net zo goed in het vermogens-veld. Op de eenheid
    is het verschil wél te zien.
    """
    if not data.get(CONF_SOLAR_ENABLED):
        return {}

    def _unit(key) -> str | None:
        state = hass.states.get(data[key]) if data.get(key) else None
        return (state.attributes.get("unit_of_measurement") or "").lower() if state else None

    errors: dict[str, str] = {}
    if _unit(CONF_SOLAR_POWER) in ENERGY_UNITS:
        errors[CONF_SOLAR_POWER] = "solar_power_is_energy"
    if _unit(CONF_SOLAR_TOTAL) in ("w", "kw", "mw", "watt", "kilowatt", "megawatt"):
        errors[CONF_SOLAR_TOTAL] = "solar_total_is_power"
    return errors


# ---------- Laadpaal ----------

# (veld, toegestane domeinen). Status mag een sensor (Peblar `cp_state`) of
# select zijn; de stroomlimiet is bij de meeste laders een `number`.
CHARGER_ENTITY_FIELDS = (
    (CONF_CHARGER_POWER, ["sensor"]),
    (CONF_CHARGER_STATUS, ["sensor", "select"]),
    (CONF_CHARGER_PLUGGED, ["binary_sensor"]),
    (CONF_CHARGER_SESSION, ["sensor"]),
    (CONF_CHARGER_TOTAL, ["sensor"]),
    (CONF_CHARGER_MAX_CURRENT, ["number", "sensor"]),
)

CHARGER_TEXT_FIELDS = (
    CONF_CHARGER_NAME,
    CONF_CHARGER_BRAND,
    CONF_CHARGER_EXTERNAL_ID,
)


def _charger_schema(defaults: dict | None = None, exclude: list[str] | None = None) -> dict:
    """Schema-dict voor de laadpaal-stap. Zelfde opzet als _solar_schema.

    Altijd getoond, standaard uit — zelfde afweging als bij zon: er is geen
    betrouwbare manier om "dit is een laadpaal" aan een entity te zien.
    """
    defaults = defaults or {}

    schema: dict = {
        vol.Required(
            CONF_CHARGER_ENABLED,
            default=bool(defaults.get(CONF_CHARGER_ENABLED, False)),
        ): bool,
    }
    for key, domains in CHARGER_ENTITY_FIELDS:
        value = defaults.get(key)
        schema[vol.Optional(
            key, description={"suggested_value": value} if value else {}
        )] = EntitySelector(EntitySelectorConfig(domain=domains, exclude_entities=exclude or []))
    # Strings, geen ints: de frontend geeft een keuze als string terug en
    # vergelijkt de bewaarde waarde daar ook als string mee. Met `vol.In([1, 3])`
    # matchte de bewaarde 3 geen enkele optie en stond er niets geselecteerd.
    # `_validate_charger` zet 'm terug naar int.
    schema[vol.Optional(
        CONF_CHARGER_PHASES,
        default=str(defaults.get(CONF_CHARGER_PHASES, DEFAULT_CHARGER_PHASES)),
    )] = SelectSelector(SelectSelectorConfig(
        options=["1", "3"],
        mode=SelectSelectorMode.LIST,
    ))
    schema[vol.Optional(
        CONF_CHARGER_INTERVAL,
        default=max(MIN_CHARGER_INTERVAL, min(MAX_CHARGER_INTERVAL, int(
            defaults.get(CONF_CHARGER_INTERVAL, DEFAULT_CHARGER_INTERVAL)
        ))),
    )] = vol.All(vol.Coerce(int), vol.Range(min=MIN_CHARGER_INTERVAL, max=MAX_CHARGER_INTERVAL))
    for key in CHARGER_TEXT_FIELDS:
        value = defaults.get(key)
        schema[vol.Optional(
            key, description={"suggested_value": value} if value else {}
        )] = str
    return schema


def _validate_charger(user_input: dict) -> tuple[dict, dict]:
    """→ (opgeschoonde config, errors). Zelfde opzet als _validate_solar."""
    cleaned = {k: v for k, v in user_input.items() if v not in ("", None)}
    if CONF_CHARGER_PHASES in cleaned:
        cleaned[CONF_CHARGER_PHASES] = int(cleaned[CONF_CHARGER_PHASES])
    if not user_input.get(CONF_CHARGER_ENABLED):
        cleaned[CONF_CHARGER_ENABLED] = False
        return cleaned, {}

    # Zonder vermogen of status valt er niets zinnigs over de lader te zeggen.
    if not (user_input.get(CONF_CHARGER_POWER) or user_input.get(CONF_CHARGER_STATUS)):
        return {}, {CONF_CHARGER_POWER: "charger_source_required"}

    cleaned[CONF_CHARGER_ENABLED] = True
    return cleaned, {}


def _charger_unit_errors(hass, data: dict) -> dict[str, str]:
    """Een energie-sensor in het vermogens-veld, of andersom."""
    if not data.get(CONF_CHARGER_ENABLED):
        return {}

    def _unit(key) -> str | None:
        state = hass.states.get(data[key]) if data.get(key) else None
        return (state.attributes.get("unit_of_measurement") or "").lower() if state else None

    errors: dict[str, str] = {}
    if _unit(CONF_CHARGER_POWER) in ENERGY_UNITS:
        errors[CONF_CHARGER_POWER] = "charger_power_is_energy"
    for key in (CONF_CHARGER_SESSION, CONF_CHARGER_TOTAL):
        if _unit(key) in ("w", "kw", "mw", "watt", "kilowatt", "megawatt"):
            errors[key] = "charger_energy_is_power"
    return errors


# ---------- Warmtepomp ----------

# (veld, toegestane domeinen). Temperaturen mogen ook uit een climate- of
# water_heater-entity komen (attribuut `current_temperature`); het setpoint
# uit een climate (`temperature`) of number. De EEBUS-add-on heeft het
# kamer-setpoint alleen op z'n thermostaat-entity.
HEATPUMP_ENTITY_FIELDS = (
    (CONF_HEATPUMP_POWER, ["sensor"]),
    (CONF_HEATPUMP_HEAT_POWER, ["sensor"]),
    (CONF_HEATPUMP_ELECTRIC_TOTAL, ["sensor"]),
    (CONF_HEATPUMP_HEAT_TOTAL, ["sensor"]),
    (CONF_HEATPUMP_MODE, ["sensor", "select", "climate", "water_heater"]),
    (CONF_HEATPUMP_OUTDOOR_TEMP, ["sensor"]),
    (CONF_HEATPUMP_FLOW_TEMP, ["sensor"]),
    (CONF_HEATPUMP_RETURN_TEMP, ["sensor"]),
    (CONF_HEATPUMP_DHW_TEMP, ["sensor", "water_heater"]),
    (CONF_HEATPUMP_ROOM_TEMP, ["sensor", "climate"]),
    (CONF_HEATPUMP_ROOM_SETPOINT, ["sensor", "number", "input_number", "climate"]),
    (CONF_HEATPUMP_BOILER, ["binary_sensor"]),
)

HEATPUMP_TEXT_FIELDS = (
    CONF_HEATPUMP_NAME,
    CONF_HEATPUMP_BRAND,
    CONF_HEATPUMP_MODEL,
    CONF_HEATPUMP_EXTERNAL_ID,
)

# Rol uit `heatpump.detect_eebus` → config-sleutel.
_EEBUS_ROLE_TO_CONF = {
    "power": CONF_HEATPUMP_POWER,
    "outdoor_temp": CONF_HEATPUMP_OUTDOOR_TEMP,
    "dhw_temp": CONF_HEATPUMP_DHW_TEMP,
    "room_temp": CONF_HEATPUMP_ROOM_TEMP,
    "room_setpoint": CONF_HEATPUMP_ROOM_SETPOINT,
    "brand": CONF_HEATPUMP_BRAND,
    "model": CONF_HEATPUMP_MODEL,
}


def _eebus_suggestions(hass) -> dict[str, Any]:
    """Voorstel uit de eigen EEBUS-add-on (Vaillant VR940), anders leeg.

    Alleen het register lezen: goedkoop, en niets wordt opgeslagen zolang de
    gebruiker het formulier niet bevestigt.
    """
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    entities = []
    for reg in ent_reg.entities.values():
        if reg.platform != "mqtt":
            continue
        device = dev_reg.async_get(reg.device_id) if reg.device_id else None
        entities.append({
            "entity_id": reg.entity_id,
            "platform": reg.platform,
            "unique_id": reg.unique_id,
            "disabled": reg.disabled_by is not None,
            "manufacturer": device.manufacturer if device else None,
            "model": device.model if device else None,
        })
    found = detect_eebus(entities)
    return {_EEBUS_ROLE_TO_CONF[k]: v for k, v in found.items() if k in _EEBUS_ROLE_TO_CONF}


def _heatpump_schema(defaults: dict | None = None, exclude: list[str] | None = None) -> dict:
    """Schema-dict voor de warmtepomp-stap. Zelfde opzet als _charger_schema.

    Altijd getoond, standaard uit: aan een entity is niet te zien dat het een
    warmtepomp is, behalve bij de eigen EEBUS-add-on (zie `_eebus_suggestions`).
    """
    defaults = defaults or {}
    schema: dict = {
        vol.Required(
            CONF_HEATPUMP_ENABLED,
            default=bool(defaults.get(CONF_HEATPUMP_ENABLED, False)),
        ): bool,
        vol.Required(
            CONF_HEATPUMP_KIND,
            default=defaults.get(CONF_HEATPUMP_KIND) if defaults.get(CONF_HEATPUMP_KIND) in HEATPUMP_KINDS else KIND_FULL,
        ): SelectSelector(SelectSelectorConfig(
            options=list(HEATPUMP_KINDS),
            mode=SelectSelectorMode.LIST,
            translation_key="heatpump_kind",
        )),
    }
    for key, domains in HEATPUMP_ENTITY_FIELDS:
        value = defaults.get(key)
        schema[vol.Optional(
            key, description={"suggested_value": value} if value else {}
        )] = EntitySelector(EntitySelectorConfig(domain=domains, exclude_entities=exclude or []))
    for key in HEATPUMP_TEXT_FIELDS:
        value = defaults.get(key)
        schema[vol.Optional(
            key, description={"suggested_value": value} if value else {}
        )] = str
    rated = defaults.get(CONF_HEATPUMP_RATED_POWER)
    schema[vol.Optional(
        CONF_HEATPUMP_RATED_POWER,
        description={"suggested_value": rated} if rated else {},
    )] = vol.All(vol.Coerce(float), vol.Range(min=RATED_POWER_MIN_KW, max=RATED_POWER_MAX_KW))
    return schema


def _validate_heatpump(user_input: dict) -> tuple[dict, dict]:
    """→ (opgeschoonde config, errors). Zelfde opzet als _validate_charger."""
    cleaned = {
        k: (v.strip() if isinstance(v, str) else v)
        for k, v in user_input.items()
        if v is not None and not (isinstance(v, str) and not v.strip())
    }
    if cleaned.get(CONF_HEATPUMP_KIND) not in HEATPUMP_KINDS:
        cleaned[CONF_HEATPUMP_KIND] = KIND_FULL
    if not user_input.get(CONF_HEATPUMP_ENABLED):
        cleaned[CONF_HEATPUMP_ENABLED] = False
        return cleaned, {}
    # Geen vermogenssensor is toegestaan: dan alleen dagcijfers (myVAILLANT).
    # De volgende stap controleert dat er dan wel dagcijfers gekozen zijn.
    if cleaned.get(CONF_HEATPUMP_BOILER) and cleaned[CONF_HEATPUMP_KIND] != KIND_HYBRID:
        return {}, {CONF_HEATPUMP_BOILER: "heatpump_boiler_needs_hybrid"}
    cleaned[CONF_HEATPUMP_ENABLED] = True
    return cleaned, {}


def _heatpump_unit_errors(hass, data: dict) -> dict[str, str]:
    """Een energie-sensor in een vermogens-veld, of andersom."""
    if not data.get(CONF_HEATPUMP_ENABLED):
        return {}

    def _unit(key) -> str | None:
        state = hass.states.get(data[key]) if data.get(key) else None
        return (state.attributes.get("unit_of_measurement") or "").lower() if state else None

    errors: dict[str, str] = {}
    for key in (CONF_HEATPUMP_POWER, CONF_HEATPUMP_HEAT_POWER):
        if _unit(key) in ENERGY_UNITS:
            errors[key] = "heatpump_power_is_energy"
    for key in (CONF_HEATPUMP_ELECTRIC_TOTAL, CONF_HEATPUMP_HEAT_TOTAL):
        if _unit(key) in ("w", "kw", "mw", "watt", "kilowatt", "megawatt"):
            errors[key] = "heatpump_energy_is_power"
    return errors


# ---------- Warmtepomp: dagcijfers van de fabrikant (myVAILLANT) ----------

HEATPUMP_DAILY_KEYS = tuple(key for _field, key in HEATPUMP_DAILY_FIELDS)


def _mypyllant_suggestions(hass) -> dict[str, list[str]]:
    """Voorstel uit myPyllant: {config-sleutel: [entity_id, …]}, anders leeg.

    Alleen het register lezen, net als `_eebus_suggestions`.
    """
    ent_reg = er.async_get(hass)
    entities = [
        {
            "entity_id": reg.entity_id,
            "platform": reg.platform,
            "original_name": reg.original_name,
            "disabled": reg.disabled_by is not None,
        }
        for reg in ent_reg.entities.values()
        if reg.platform == "mypyllant"
    ]
    found = detect_mypyllant(entities)
    return {key: found[field] for field, key in HEATPUMP_DAILY_FIELDS if field in found}


def _heatpump_daily_schema(defaults: dict | None = None, exclude: list[str] | None = None) -> dict:
    """Zes optionele multi-selects (sensor-domein), één per payload-veld."""
    defaults = defaults or {}
    schema: dict = {}
    for key in HEATPUMP_DAILY_KEYS:
        value = defaults.get(key) or []
        schema[vol.Optional(
            key, description={"suggested_value": value} if value else {}
        )] = EntitySelector(EntitySelectorConfig(
            domain="sensor", multiple=True, exclude_entities=exclude or [],
        ))
    return schema


def _heatpump_daily_unit_errors(hass, selected: dict[str, list[str]]) -> dict[str, str]:
    """Elke gekozen sensor moet een energie-eenheid hebben (Wh/kWh/MWh).

    Een sensor die nu `unavailable` is of nog niet geladen kunnen we niet
    controleren; die laten we door (de push slaat een waarde zonder
    energie-eenheid sowieso over).
    """
    errors: dict[str, str] = {}
    for key, entity_ids in selected.items():
        for entity_id in entity_ids or []:
            state = hass.states.get(entity_id)
            if state is None or state.state in ("unavailable", "unknown"):
                continue
            if not is_energy_unit(state.attributes.get("unit_of_measurement")):
                errors[key] = "heatpump_daily_not_energy"
                break
    return errors


# Velden die de OptionsFlow leeg moet kunnen máken. Per stap gegroepeerd,
# want alleen een stap die daadwerkelijk getoond is mag z'n velden wissen.
CLEARABLE_BATTERY_FIELDS = (
    *BATTERY_ENTITY_FIELDS, *BATTERY_TEXT_FIELDS, CONF_BATTERY_CAPACITY,
)
CLEARABLE_SOLAR_FIELDS = (
    *SOLAR_ENTITY_FIELDS, *SOLAR_TEXT_FIELDS, CONF_SOLAR_CAPACITY,
)
CLEARABLE_CHARGER_FIELDS = (
    *(key for key, _ in CHARGER_ENTITY_FIELDS), *CHARGER_TEXT_FIELDS,
)
CLEARABLE_HEATPUMP_FIELDS = (
    *(key for key, _ in HEATPUMP_ENTITY_FIELDS), *HEATPUMP_TEXT_FIELDS,
    CONF_HEATPUMP_RATED_POWER,
)


def _appliance_entity_ids(hass, stored) -> list[str]:
    """Opgeslagen registry-UUID's → huidige entity_ids voor het formulier."""
    ent_reg = er.async_get(hass)
    out = []
    for value in stored or []:
        entity_id = er.async_resolve_entity_id(ent_reg, value)
        if entity_id and entity_id not in out:
            out.append(entity_id)
    return out


def _appliance_refs(hass, entity_ids) -> list[str]:
    """Gekozen entity_ids → registry-UUID's (stabiel bij hernoemen).

    Een sensor zonder registry-entry (geen unique_id) heeft geen UUID; die
    bewaren we als entity_id.
    """
    ent_reg = er.async_get(hass)
    out = []
    for entity_id in entity_ids or []:
        reg = ent_reg.async_get(entity_id)
        ref = reg.id if reg is not None else entity_id
        if ref not in out:
            out.append(ref)
    return out


def _appliance_unit_errors(hass, entity_ids) -> dict[str, str]:
    """Een energiesensor (Wh/kWh) tussen de vermogenssensoren."""
    for entity_id in entity_ids or []:
        state = hass.states.get(entity_id)
        unit = (state.attributes.get("unit_of_measurement") or "").lower() if state else ""
        if unit in ENERGY_UNITS:
            return {CONF_APPLIANCES: "appliance_power_is_energy"}
    return {}


def _cleared(data: dict[str, Any], keys) -> dict[str, Any]:
    """Zet ontbrekende `keys` expliciet op `None` i.p.v. ze weg te laten.

    Nodig omdat een sleutel wéglaten in de OptionsFlow niet "leeg" betekent.
    De OptionsFlow schrijft naar `entry.options`, maar elke lezer — het
    formulier zelf, `__init__.py`, de coordinators — leest
    `options.get(k, data.get(k))`. Wat je in de eerste setup invulde staat in
    `entry.data` en komt daar dus doodleuk weer bovendrijven zodra de sleutel
    in de options ontbreekt: een verkeerd gekozen sensor was daardoor niet
    meer weg te krijgen, hoe vaak je het veld ook leegmaakte.

    Een expliciete `None` in de options wint wél van `entry.data`, en leest
    overal als "niet ingesteld" — dezelfde uitkomst als nooit ingevuld.
    """
    return {**{k: None for k in keys}, **data}


class SlimHuysConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Multi-step setup wizard."""

    _p1_data: dict[str, Any] = {}

    VERSION = 2

    def __init__(self) -> None:
        self._suppliers: list[dict[str, Any]] = []
        self._base_url: str = DEFAULT_BASE_URL
        self._api_key: str | None = None
        self._user_email: str | None = None
        self._supplier: str = DEFAULT_SUPPLIER
        self._has_p1_meter: bool = False
        self._mode: str = P1_MODE_NONE

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        """Stap 1: API-key + base URL."""
        errors: dict[str, str] = {}

        if user_input is not None:
            self._base_url = user_input.get(CONF_BASE_URL, DEFAULT_BASE_URL).rstrip("/")
            self._api_key = user_input[CONF_API_KEY].strip()

            # De API-key gaat als Bearer-header mee: nooit over http.
            if not is_secure_base_url(self._base_url):
                errors["base"] = "insecure_base_url"
                return self.async_show_form(
                    step_id="user",
                    data_schema=self._user_schema(),
                    errors=errors,
                )

            session = async_get_clientsession(self.hass)
            client = SlimHuysClient(session, self._base_url, self._api_key)
            try:
                profile = await client.whoami()
                self._user_email = profile.get("email")
                # `has_p1_meter` bepaalt de default-keuze op de mode-step.
                self._has_p1_meter = bool(profile.get("has_p1_meter"))
                self._suppliers = await client.suppliers()
            except SlimHuysAuthError:
                errors["base"] = "invalid_auth"
            except SlimHuysApiError as err:
                _LOGGER.warning("SlimHuys API onbereikbaar: %s", err)
                errors["base"] = "cannot_connect"

            if not errors:
                await self.async_set_unique_id(self._user_email)
                self._abort_if_unique_id_configured()
                return await self.async_step_supplier()

        return self.async_show_form(
            step_id="user",
            data_schema=self._user_schema(),
            errors=errors,
        )

    @staticmethod
    def _user_schema() -> vol.Schema:
        return vol.Schema(
            {
                # API-key is een secret: masker 'm in de UI i.p.v. plain text.
                vol.Required(CONF_API_KEY): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
                vol.Optional(CONF_BASE_URL, default=DEFAULT_BASE_URL): str,
            }
        )

    async def async_step_supplier(self, user_input: dict[str, Any] | None = None):
        """Stap 2: leverancier kiezen."""
        if user_input is not None:
            self._supplier = user_input[CONF_SUPPLIER]
            return await self.async_step_p1_mode()

        choices = {s["id"]: s["name"] for s in self._suppliers if s.get("active", True)}
        if not choices:
            choices = {DEFAULT_SUPPLIER: "Frank Energie"}

        return self.async_show_form(
            step_id="supplier",
            data_schema=vol.Schema(
                {vol.Required(CONF_SUPPLIER, default=DEFAULT_SUPPLIER): vol.In(choices)}
            ),
        )

    async def async_step_p1_mode(self, user_input: dict[str, Any] | None = None):
        """Stap 3: kies P1-bron (none/push/pull). Default volgt `has_p1_meter`."""
        if user_input is not None:
            self._mode = user_input[CONF_P1_MODE]
            if self._mode == P1_MODE_PULL:
                return await self.async_step_p1_pull()
            if self._mode == P1_MODE_PUSH:
                return await self.async_step_p1_push()
            return await self._continue_to_battery({CONF_P1_MODE: P1_MODE_NONE})

        default_mode = P1_MODE_PULL if self._has_p1_meter else P1_MODE_PUSH
        return self.async_show_form(
            step_id="p1_mode",
            data_schema=vol.Schema({
                vol.Required(CONF_P1_MODE, default=default_mode): vol.In({
                    P1_MODE_NONE: "none",
                    P1_MODE_PUSH: "push",
                    P1_MODE_PULL: "pull",
                }),
            }),
            description_placeholders={
                "has_p1_meter": "ja" if self._has_p1_meter else "nee",
            },
        )

    async def async_step_p1_pull(self, user_input: dict[str, Any] | None = None):
        """Stap 4a (pull-mode): polling-fallback + probe-toggles. Geen DSMR-dropdowns."""
        if user_input is not None:
            return await self._continue_to_battery({
                CONF_P1_MODE: P1_MODE_PULL,
                CONF_PULL_POLL_FALLBACK: bool(user_input.get(
                    CONF_PULL_POLL_FALLBACK, DEFAULT_PULL_POLL_FALLBACK
                )),
                CONF_PULL_PROBE_AT_SETUP: bool(user_input.get(
                    CONF_PULL_PROBE_AT_SETUP, DEFAULT_PULL_PROBE_AT_SETUP
                )),
            })

        return self.async_show_form(
            step_id="p1_pull",
            data_schema=vol.Schema({
                vol.Required(
                    CONF_PULL_POLL_FALLBACK, default=DEFAULT_PULL_POLL_FALLBACK,
                ): bool,
                vol.Required(
                    CONF_PULL_PROBE_AT_SETUP, default=DEFAULT_PULL_PROBE_AT_SETUP,
                ): bool,
            }),
        )

    async def async_step_p1_push(self, user_input: dict[str, Any] | None = None):
        """Stap 4b (push-mode): DSMR-sensors selecteren — bestaande logica."""
        if user_input is not None:
            data: dict[str, Any] = {
                CONF_P1_MODE: P1_MODE_PUSH,
                CONF_P1_ENABLED: True,
                CONF_P1_CONSUMPTION: user_input.get(CONF_P1_CONSUMPTION),
                CONF_P1_DELIVERY: user_input.get(CONF_P1_DELIVERY),
                CONF_P1_POWER: user_input.get(CONF_P1_POWER),
                CONF_P1_INTERVAL: int(user_input.get(CONF_P1_INTERVAL, DEFAULT_P1_INTERVAL)),
            }
            for opt_key in (
                CONF_P1_CONSUMPTION_T2, CONF_P1_DELIVERY_T2,
                CONF_P1_VOLTAGE_L1, CONF_P1_VOLTAGE_L2, CONF_P1_VOLTAGE_L3,
                CONF_P1_CURRENT_L1, CONF_P1_CURRENT_L2, CONF_P1_CURRENT_L3,
                CONF_P1_POWER_L1, CONF_P1_POWER_L2, CONF_P1_POWER_L3,
                CONF_P1_POWER_RETURNED_L1, CONF_P1_POWER_RETURNED_L2, CONF_P1_POWER_RETURNED_L3,
                CONF_P1_POWER_RETURNED, CONF_P1_GAS,
            ):
                if user_input.get(opt_key):
                    data[opt_key] = user_input[opt_key]
            return await self._continue_to_battery(data)

        suggestions = _detect_dsmr_sensors(self.hass)
        energy_sensors = _energy_sensors(self.hass)
        power_sensors = _power_sensors(self.hass)
        voltage_sensors = _voltage_sensors(self.hass)
        current_sensors = _current_sensors(self.hass)
        gas_sensors = _gas_sensors(self.hass)

        energy_choices = {s: s for s in energy_sensors}
        power_choices = {s: s for s in power_sensors}
        voltage_choices = {s: s for s in voltage_sensors}
        current_choices = {s: s for s in current_sensors}
        gas_choices = {s: s for s in gas_sensors}

        # Geen totaalstand maar wel tarief 1 + 2 (ESPHome-DSMR)? Dan staat
        # tarief 1 als hoofdsensor en tarief 2 in het extra veld eronder.
        default_consumption, default_consumption_t2 = pick_register(
            suggestions["consumption"], energy_sensors
        )
        default_consumption = default_consumption or (energy_sensors[0] if energy_sensors else None)
        default_delivery, default_delivery_t2 = pick_register(
            suggestions["delivery"], energy_sensors
        )
        # Geen blinde terugval op "de tweede kWh-sensor" meer: een HomeWizard
        # zonder ooit teruglevering publiceert geen (of een uitgeschakelde)
        # `energy_export`, en dan kwam er een willekeurige sensor in te staan.
        # Leeg is goed: de push stuurt dan 0 als teruglevering.
        default_power = next(
            (s for s in suggestions["power"] if s in power_sensors), None
        ) or (power_sensors[0] if power_sensors else None)

        schema_dict: dict[Any, Any] = {}
        if energy_choices and power_choices:
            schema_dict.update({
                vol.Required(CONF_P1_CONSUMPTION, default=default_consumption or vol.UNDEFINED): vol.In(energy_choices),
                _optional_sensor(CONF_P1_DELIVERY, default_delivery): vol.In(energy_choices),
                _optional_sensor(CONF_P1_CONSUMPTION_T2, default_consumption_t2): vol.In(energy_choices),
                _optional_sensor(CONF_P1_DELIVERY_T2, default_delivery_t2): vol.In(energy_choices),
                vol.Required(CONF_P1_POWER, default=default_power or vol.UNDEFINED): vol.In(power_choices),
                vol.Optional(CONF_P1_INTERVAL, default=DEFAULT_P1_INTERVAL): vol.All(
                    vol.Coerce(int), vol.Range(min=MIN_P1_INTERVAL, max=MAX_P1_INTERVAL)
                ),
            })
            _add_optional_phase_fields(
                schema_dict,
                voltage_choices, current_choices, power_choices, gas_choices,
                voltage_sensors, current_sensors, power_sensors, gas_sensors,
            )

        return self.async_show_form(
            step_id="p1_push",
            data_schema=vol.Schema(schema_dict),
            description_placeholders={
                "energy_count": str(len(energy_sensors)),
                "power_count": str(len(power_sensors)),
            },
        )

    async def _continue_to_battery(self, p1_data: dict[str, Any]):
        """Batterij-stap, ongeacht P1-mode — een batterij staat daar los van.

        Geen batterij-achtige sensor in dit huis? Dan de stap overslaan; een
        leeg formulier is alleen maar een extra klik in de wizard.
        """
        self._p1_data = p1_data
        if not _has_battery_candidates(self.hass):
            return await self._continue_to_solar(p1_data)
        return await self.async_step_battery()

    async def async_step_battery(self, user_input: dict[str, Any] | None = None):
        """Stap 5: thuisbatterij → SlimHuys (optioneel)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            battery_data, errors = _validate_battery(user_input)
            if not errors:
                return await self._continue_to_solar({**self._p1_data, **battery_data})

        return self.async_show_form(
            step_id="battery",
            data_schema=vol.Schema(_battery_schema(*_without_own(self.hass, user_input))),
            errors=errors,
        )

    async def _continue_to_solar(self, data: dict[str, Any]):
        """Altijd tonen — zie de toelichting bij de zonnepanelen-helpers."""
        self._p1_data = data
        return await self.async_step_solar()

    async def async_step_solar(self, user_input: dict[str, Any] | None = None):
        """Stap 6: zonnepanelen → SlimHuys (optioneel)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            solar_data, errors = _validate_solar(user_input)
            errors = errors or _solar_unit_errors(self.hass, solar_data)
            if not errors:
                self._p1_data = {**self._p1_data, **solar_data}
                return await self.async_step_charger()

        return self.async_show_form(
            step_id="solar",
            data_schema=vol.Schema(_solar_schema(*_without_own(self.hass, user_input))),
            errors=errors,
        )

    async def async_step_charger(self, user_input: dict[str, Any] | None = None):
        """Stap 7: laadpaal → SlimHuys (optioneel)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            charger_data, errors = _validate_charger(user_input)
            errors = errors or _charger_unit_errors(self.hass, charger_data)
            if not errors:
                return self._finish_entry({**self._p1_data, **charger_data})

        return self.async_show_form(
            step_id="charger",
            data_schema=vol.Schema(_charger_schema(*_without_own(self.hass, user_input))),
            errors=errors,
        )

    def _finish_entry(self, p1_data: dict[str, Any]):
        return self.async_create_entry(
            title=f"SlimHuys ({self._user_email})",
            data={
                CONF_API_KEY: self._api_key,
                CONF_BASE_URL: self._base_url,
                CONF_SUPPLIER: self._supplier,
                **p1_data,
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return SlimHuysOptionsFlow()


class SlimHuysOptionsFlow(config_entries.OptionsFlow):
    """Wijzig leverancier + P1-mode achteraf.

    HA 2024.11+ stelt self.config_entry automatisch in — geen __init__
    nodig (en de oude pattern conflicteert met de nieuwe property).
    Vandaar de minimum-versie in hacs.json.
    """

    def __init__(self) -> None:
        self._supplier_choice: str | None = None
        self._mode_choice: str | None = None
        self._p1_data: dict[str, Any] = {}
        self._p1_optional_shown: list[str] = []

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        """Stap 1: leverancier + mode in één form."""
        entry = self.config_entry

        try:
            session = async_get_clientsession(self.hass)
            client = SlimHuysClient(
                session, entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL)
            )
            suppliers = await client.suppliers()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("OptionsFlow kon suppliers niet laden: %s", err)
            suppliers = []

        choices = {s["id"]: s["name"] for s in suppliers if s.get("active", True)} or {
            DEFAULT_SUPPLIER: "Frank Energie"
        }

        def get(key, default=None):
            return entry.options.get(key, entry.data.get(key, default))

        if user_input is not None:
            self._supplier_choice = user_input[CONF_SUPPLIER]
            self._mode_choice = user_input[CONF_P1_MODE]
            if self._mode_choice == P1_MODE_PULL:
                return await self.async_step_p1_pull()
            if self._mode_choice == P1_MODE_PUSH:
                return await self.async_step_p1_push()
            return await self._continue_to_battery({})

        current_supplier = get(CONF_SUPPLIER, DEFAULT_SUPPLIER)
        current_mode = get(CONF_P1_MODE, P1_MODE_PUSH if get(CONF_P1_ENABLED) else P1_MODE_NONE)

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(CONF_SUPPLIER, default=current_supplier): vol.In(choices),
                vol.Required(CONF_P1_MODE, default=current_mode): vol.In({
                    P1_MODE_NONE: "none",
                    P1_MODE_PUSH: "push",
                    P1_MODE_PULL: "pull",
                }),
            }),
        )

    async def async_step_p1_pull(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            return await self._continue_to_battery({
                CONF_PULL_POLL_FALLBACK: bool(user_input.get(
                    CONF_PULL_POLL_FALLBACK, DEFAULT_PULL_POLL_FALLBACK
                )),
                CONF_PULL_PROBE_AT_SETUP: bool(user_input.get(
                    CONF_PULL_PROBE_AT_SETUP, DEFAULT_PULL_PROBE_AT_SETUP
                )),
            })

        entry = self.config_entry

        def get(key, default=None):
            return entry.options.get(key, entry.data.get(key, default))

        return self.async_show_form(
            step_id="p1_pull",
            data_schema=vol.Schema({
                vol.Required(
                    CONF_PULL_POLL_FALLBACK,
                    default=bool(get(CONF_PULL_POLL_FALLBACK, DEFAULT_PULL_POLL_FALLBACK)),
                ): bool,
                vol.Required(
                    CONF_PULL_PROBE_AT_SETUP,
                    default=bool(get(CONF_PULL_PROBE_AT_SETUP, DEFAULT_PULL_PROBE_AT_SETUP)),
                ): bool,
            }),
        )

    async def async_step_p1_push(self, user_input: dict[str, Any] | None = None):
        entry = self.config_entry

        def get(key, default=None):
            return entry.options.get(key, entry.data.get(key, default))

        if user_input is not None:
            cleaned = {k: v for k, v in user_input.items() if v != ""}
            cleaned[CONF_P1_ENABLED] = True
            return await self._continue_to_battery(
                _cleared(cleaned, self._p1_optional_shown)
            )

        energy_sensors = _energy_sensors(self.hass)
        power_sensors = _power_sensors(self.hass)
        voltage_sensors = _voltage_sensors(self.hass)
        current_sensors = _current_sensors(self.hass)
        gas_sensors = _gas_sensors(self.hass)

        # Een eigen SlimHuys-sensor die ooit als bron gekozen is, telt als
        # niet ingesteld: niet voorinvullen en niet terugzetten in de lijst.
        own = _own_entity_ids(self.hass)

        def get_source(key):
            value = get(key)
            return None if value in own else value

        current_p1_consumption = get_source(CONF_P1_CONSUMPTION)
        current_p1_delivery = get_source(CONF_P1_DELIVERY)
        current_p1_power = get_source(CONF_P1_POWER)

        # Al ingestelde keuzes erbij, ook als de sensor nu buiten het
        # unit-filter valt — zie `_with_configured`.
        current_p1_consumption_t2 = get_source(CONF_P1_CONSUMPTION_T2)
        current_p1_delivery_t2 = get_source(CONF_P1_DELIVERY_T2)
        energy_choices = _with_configured(
            {s: s for s in energy_sensors}, current_p1_consumption, current_p1_delivery,
            current_p1_consumption_t2, current_p1_delivery_t2,
        )
        power_choices = _with_configured(
            {s: s for s in power_sensors},
            current_p1_power,
            *(get_source(k) for k in (
                CONF_P1_POWER_L1, CONF_P1_POWER_L2, CONF_P1_POWER_L3,
                CONF_P1_POWER_RETURNED_L1, CONF_P1_POWER_RETURNED_L2,
                CONF_P1_POWER_RETURNED_L3, CONF_P1_POWER_RETURNED,
            )),
        )
        voltage_choices = _with_configured(
            {s: s for s in voltage_sensors},
            *(get_source(k) for k in (CONF_P1_VOLTAGE_L1, CONF_P1_VOLTAGE_L2, CONF_P1_VOLTAGE_L3)),
        )
        current_choices = _with_configured(
            {s: s for s in current_sensors},
            *(get_source(k) for k in (CONF_P1_CURRENT_L1, CONF_P1_CURRENT_L2, CONF_P1_CURRENT_L3)),
        )
        gas_choices = _with_configured({s: s for s in gas_sensors}, get_source(CONF_P1_GAS))

        def safe_default(value, choices):
            return value if value in choices else vol.UNDEFINED

        # Clamp de prefill op het schema-bereik, anders ketst het formulier
        # af op zijn eigen ingevulde waarde bij opslaan.
        current_p1_interval = max(
            MIN_P1_INTERVAL,
            min(MAX_P1_INTERVAL, int(get(CONF_P1_INTERVAL, DEFAULT_P1_INTERVAL))),
        )

        schema_dict: dict[Any, Any] = {}
        if energy_choices and power_choices:
            schema_dict.update({
                vol.Required(CONF_P1_CONSUMPTION, default=safe_default(current_p1_consumption, energy_choices)): vol.In(energy_choices),
                _optional_sensor(CONF_P1_DELIVERY, current_p1_delivery): vol.In(energy_choices),
                _optional_sensor(CONF_P1_CONSUMPTION_T2, current_p1_consumption_t2): vol.In(energy_choices),
                _optional_sensor(CONF_P1_DELIVERY_T2, current_p1_delivery_t2): vol.In(energy_choices),
                vol.Required(CONF_P1_POWER, default=safe_default(current_p1_power, power_choices)): vol.In(power_choices),
                vol.Optional(CONF_P1_INTERVAL, default=current_p1_interval): vol.All(
                    vol.Coerce(int), vol.Range(min=MIN_P1_INTERVAL, max=MAX_P1_INTERVAL)
                ),
            })
            optional_defaults = {
                k: v for k in (
                    CONF_P1_VOLTAGE_L1, CONF_P1_VOLTAGE_L2, CONF_P1_VOLTAGE_L3,
                    CONF_P1_CURRENT_L1, CONF_P1_CURRENT_L2, CONF_P1_CURRENT_L3,
                    CONF_P1_POWER_L1, CONF_P1_POWER_L2, CONF_P1_POWER_L3,
                    CONF_P1_POWER_RETURNED_L1, CONF_P1_POWER_RETURNED_L2, CONF_P1_POWER_RETURNED_L3,
                    CONF_P1_POWER_RETURNED, CONF_P1_GAS,
                ) if (v := get_source(k))
            }
            # Onthoud wélke optionele velden op het scherm stonden: alleen die
            # mag `_cleared` straks leegmaken. Een veld dat er niet was (geen
            # gas-sensor in huis bijvoorbeeld) heeft de gebruiker ook niet
            # kunnen wissen, en hoort z'n waarde te houden.
            self._p1_optional_shown = _add_optional_phase_fields(
                schema_dict,
                voltage_choices, current_choices, power_choices, gas_choices,
                voltage_sensors, current_sensors, power_sensors, gas_sensors,
                defaults=optional_defaults,
                suggest=False,
            )
            # De tarief-2-velden staan altijd op dit scherm, dus leegmaken
            # moet ze ook echt wissen (zie `_cleared`).
            self._p1_optional_shown = [
                *self._p1_optional_shown, CONF_P1_CONSUMPTION_T2, CONF_P1_DELIVERY_T2,
                CONF_P1_DELIVERY,
            ]

        return self.async_show_form(
            step_id="p1_push",
            data_schema=vol.Schema(schema_dict),
        )

    async def _continue_to_battery(self, p1_data: dict[str, Any]):
        self._p1_data = p1_data
        # Anders dan bij de eerste setup slaan we de stap niet over als er
        # geen kandidaat-sensor is: wie de batterij ooit ingesteld heeft moet
        # 'm ook kunnen uitzetten wanneer de omvormer offline staat.
        entry = self.config_entry
        configured = entry.options.get(
            CONF_BATTERY_ENABLED, entry.data.get(CONF_BATTERY_ENABLED, False)
        )
        if not configured and not _has_battery_candidates(self.hass):
            return await self._continue_to_solar(p1_data)
        return await self.async_step_battery()

    async def async_step_battery(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            battery_data, errors = _validate_battery(user_input)
            if not errors:
                return await self._continue_to_solar({
                    **self._p1_data,
                    **_cleared(battery_data, CLEARABLE_BATTERY_FIELDS),
                })

        entry = self.config_entry

        def get(key, default=None):
            return entry.options.get(key, entry.data.get(key, default))

        defaults = user_input or {
            k: v for k in (
                CONF_BATTERY_ENABLED, CONF_BATTERY_INVERT_POWER, CONF_BATTERY_INTERVAL,
                CONF_BATTERY_CAPACITY, *BATTERY_ENTITY_FIELDS, *BATTERY_TEXT_FIELDS,
            ) if (v := get(k)) is not None
        }
        return self.async_show_form(
            step_id="battery",
            data_schema=vol.Schema(_battery_schema(*_without_own(self.hass, defaults))),
            errors=errors,
        )

    async def _continue_to_solar(self, data: dict[str, Any]):
        self._p1_data = data
        return await self.async_step_solar()

    async def async_step_solar(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            solar_data, errors = _validate_solar(user_input)
            errors = errors or _solar_unit_errors(self.hass, solar_data)
            if not errors:
                self._p1_data = {
                    **self._p1_data,
                    **_cleared(solar_data, CLEARABLE_SOLAR_FIELDS),
                }
                return await self.async_step_charger()

        entry = self.config_entry

        def get(key, default=None):
            return entry.options.get(key, entry.data.get(key, default))

        defaults = user_input or {
            k: v for k in (
                CONF_SOLAR_ENABLED, CONF_SOLAR_INTERVAL, CONF_SOLAR_CAPACITY,
                *SOLAR_ENTITY_FIELDS, *SOLAR_TEXT_FIELDS,
            ) if (v := get(k)) is not None
        }
        return self.async_show_form(
            step_id="solar",
            data_schema=vol.Schema(_solar_schema(*_without_own(self.hass, defaults))),
            errors=errors,
        )

    async def async_step_charger(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            charger_data, errors = _validate_charger(user_input)
            errors = errors or _charger_unit_errors(self.hass, charger_data)
            if not errors:
                self._p1_data = {
                    **self._p1_data,
                    **_cleared(charger_data, CLEARABLE_CHARGER_FIELDS),
                }
                return await self.async_step_heatpump()

        entry = self.config_entry

        def get(key, default=None):
            return entry.options.get(key, entry.data.get(key, default))

        defaults = user_input or {
            k: v for k in (
                CONF_CHARGER_ENABLED, CONF_CHARGER_INTERVAL, CONF_CHARGER_PHASES,
                *(key for key, _ in CHARGER_ENTITY_FIELDS), *CHARGER_TEXT_FIELDS,
            ) if (v := get(k)) is not None
        }
        return self.async_show_form(
            step_id="charger",
            data_schema=vol.Schema(_charger_schema(*_without_own(self.hass, defaults))),
            errors=errors,
        )

    async def async_step_heatpump(self, user_input: dict[str, Any] | None = None):
        """Warmtepomp (volledig of hybride) → SlimHuys (optioneel).

        Nog nooit ingesteld? Dan vullen we voor uit de eigen EEBUS-add-on, als
        die er is. Wie al iets ingesteld heeft krijgt z'n eigen keuzes terug,
        nooit een voorstel eroverheen.
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            heatpump_data, errors = _validate_heatpump(user_input)
            errors = errors or _heatpump_unit_errors(self.hass, heatpump_data)
            if not errors:
                self._p1_data = {
                    **self._p1_data,
                    **_cleared(heatpump_data, CLEARABLE_HEATPUMP_FIELDS),
                }
                if heatpump_data.get(CONF_HEATPUMP_ENABLED):
                    return await self.async_step_heatpump_daily()
                return await self.async_step_appliances()

        entry = self.config_entry

        def get(key, default=None):
            return entry.options.get(key, entry.data.get(key, default))

        if user_input is not None:
            defaults = user_input
        else:
            defaults = {
                k: v for k in (
                    CONF_HEATPUMP_ENABLED, CONF_HEATPUMP_KIND, CONF_HEATPUMP_RATED_POWER,
                    *(key for key, _ in HEATPUMP_ENTITY_FIELDS), *HEATPUMP_TEXT_FIELDS,
                ) if (v := get(k)) is not None
            }
            if not get(CONF_HEATPUMP_POWER):
                suggestions = _eebus_suggestions(self.hass)
                defaults = {**suggestions, **defaults}
        return self.async_show_form(
            step_id="heatpump",
            data_schema=vol.Schema(_heatpump_schema(*_without_own(self.hass, defaults))),
            errors=errors,
        )

    async def async_step_heatpump_daily(self, user_input: dict[str, Any] | None = None):
        """Dagcijfers van myVAILLANT (myPyllant) → SlimHuys (optioneel).

        Alleen getoond als de warmtepomp-push aan staat: de dagcijfers horen
        bij dezelfde warmtepomp (zelfde `external_id`). Zolang de gebruiker
        hier nog nooit iets opsloeg vullen we voor uit myPyllant; een eerder
        opgeslagen keuze (ook een lege) wint altijd. Altijd lijsten opslaan,
        ook leeg, zodat `entry.data` niet terug kan komen (zie `_cleared`).
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            selected = {key: list(user_input.get(key) or []) for key in HEATPUMP_DAILY_KEYS}
            errors = _heatpump_daily_unit_errors(self.hass, selected)
            if not errors and not has_push_source(
                self._p1_data.get(CONF_HEATPUMP_POWER), selected
            ):
                errors = {"base": "heatpump_needs_source"}
            if not errors:
                self._p1_data = {
                    **self._p1_data,
                    **{key: _appliance_refs(self.hass, ids) for key, ids in selected.items()},
                }
                return await self.async_step_appliances()
            defaults: dict[str, Any] = selected
        else:
            entry = self.config_entry
            stored = {
                key: entry.options.get(key, entry.data.get(key)) for key in HEATPUMP_DAILY_KEYS
            }
            if all(value is None for value in stored.values()):
                defaults = _mypyllant_suggestions(self.hass)
            else:
                defaults = {
                    key: _appliance_entity_ids(self.hass, value)
                    for key, value in stored.items()
                }
        return self.async_show_form(
            step_id="heatpump_daily",
            data_schema=vol.Schema(_heatpump_daily_schema(*_without_own(self.hass, defaults))),
            errors=errors,
        )

    async def async_step_appliances(self, user_input: dict[str, Any] | None = None):
        """Apparaten met energiemeting (stekkers) → SlimHuys.

        Alleen vermogenssensoren kiezen; de energiesensor op hetzelfde
        apparaat zoekt de push zelf. Lege selectie = functie uit. Altijd als
        lijst opslaan (ook leeg), anders komt een eerdere keuze uit
        `entry.data` weer bovendrijven (zie `_cleared`).
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            selected = user_input.get(CONF_APPLIANCES) or []
            errors = _appliance_unit_errors(self.hass, selected)
            if not errors:
                return self._save_options({
                    **self._p1_data,
                    CONF_APPLIANCES: _appliance_refs(self.hass, selected),
                })

        entry = self.config_entry
        current = (
            user_input.get(CONF_APPLIANCES)
            if user_input is not None
            else _appliance_entity_ids(
                self.hass,
                entry.options.get(CONF_APPLIANCES, entry.data.get(CONF_APPLIANCES)),
            )
        ) or []
        cleaned, exclude = _without_own(self.hass, {CONF_APPLIANCES: current})
        current = cleaned[CONF_APPLIANCES]
        return self.async_show_form(
            step_id="appliances",
            data_schema=vol.Schema({
                vol.Optional(
                    CONF_APPLIANCES, description={"suggested_value": current}
                ): EntitySelector(EntitySelectorConfig(
                    domain="sensor", device_class="power", multiple=True,
                    exclude_entities=exclude,
                )),
            }),
            errors=errors,
        )

    def _save_options(self, p1_data: dict[str, Any]):
        return self.async_create_entry(
            title="",
            data={
                CONF_SUPPLIER: self._supplier_choice,
                CONF_P1_MODE: self._mode_choice,
                **p1_data,
            },
        )
