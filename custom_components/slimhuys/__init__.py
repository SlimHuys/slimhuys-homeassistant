"""SlimHuys integration entrypoint."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
    async_track_utc_time_change,
)
from homeassistant.util import dt as dt_util

from .api import SlimHuysApiError, SlimHuysClient
from .appliances import (
    ApplianceBuffer,
    appliance_name,
    energy_kwh,
    external_id_for,
    make_reading,
    pick_energy_sensor,
    power_w,
)
from . import heatpump as hp
from . import p1_push
from .const import (
    APPLIANCE_FLUSH_INTERVAL,
    CONF_APPLIANCES,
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
    DEFAULT_BATTERY_INTERVAL,
    MAX_BATTERY_INTERVAL,
    MIN_BATTERY_INTERVAL,
    CONF_API_KEY,
    CONF_BASE_URL,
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
    HEATPUMP_DAILY_MIN_INTERVAL,
    HEATPUMP_DAILY_SAFETY_INTERVAL,
    HEATPUMP_DAILY_TICK,
    HEATPUMP_INTERVAL,
    CONF_SOLAR_CAPACITY,
    CONF_SOLAR_ENABLED,
    CONF_SOLAR_EXTERNAL_ID,
    CONF_SOLAR_INTERVAL,
    CONF_SOLAR_NAME,
    CONF_SOLAR_POWER,
    CONF_SOLAR_TOTAL,
    CONF_SUPPLIER,
    DEFAULT_BASE_URL,
    DEFAULT_P1_INTERVAL,
    DEFAULT_PULL_POLL_FALLBACK,
    DEFAULT_PULL_PROBE_AT_SETUP,
    DEFAULT_CHARGER_INTERVAL,
    DEFAULT_CHARGER_PHASES,
    DEFAULT_SOLAR_INTERVAL,
    ENERGY_UNITS,
    DEFAULT_SUPPLIER,
    DOMAIN,
    MAX_P1_INTERVAL,
    MAX_CHARGER_INTERVAL,
    MAX_SOLAR_INTERVAL,
    MIN_P1_INTERVAL,
    MIN_CHARGER_INTERVAL,
    MIN_SOLAR_INTERVAL,
    P1_MODE_NONE,
    P1_MODE_PULL,
    P1_MODE_PUSH,
    PUSH_BACKOFF_MAX_FAILURES,
    PUSH_BACKOFF_MAX_INTERVAL,
    PUSH_BLOCKED_RETRY_INTERVAL,
    SERVICE_PUSH_READING,
    SOLAR_POWER_STALE_SECONDS,
)
from .coordinator import SlimHuysCoordinator
from .poll_schedule import POLL_MINUTES, poll_offset_seconds
from .live_coordinator import SlimHuysLiveCoordinator
from .p1_sensors import sum_registers
from .usage_coordinator import SlimHuysUsageCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor", "binary_sensor"]

# Optionele velden voor de push_reading-service. Volledige spiegel van wat
# /v1/me/readings accepteert; users kunnen via automation 1-op-1 doorzetten.
PUSH_READING_SCHEMA = vol.Schema(
    {
        vol.Required("consumption_kwh_total"): vol.Coerce(float),
        vol.Required("delivered_kwh_total"): vol.Coerce(float),
        vol.Required("active_power_w"): vol.Coerce(int),
        vol.Optional("active_power_returned_w", default=0): vol.Coerce(int),
        vol.Optional("voltage_l1"): vol.Coerce(float),
        vol.Optional("voltage_l2"): vol.Coerce(float),
        vol.Optional("voltage_l3"): vol.Coerce(float),
        vol.Optional("current_l1_a"): vol.Coerce(float),
        vol.Optional("current_l2_a"): vol.Coerce(float),
        vol.Optional("current_l3_a"): vol.Coerce(float),
        vol.Optional("active_power_l1_w"): vol.Coerce(int),
        vol.Optional("active_power_l2_w"): vol.Coerce(int),
        vol.Optional("active_power_l3_w"): vol.Coerce(int),
        vol.Optional("active_power_returned_l1_w"): vol.Coerce(int),
        vol.Optional("active_power_returned_l2_w"): vol.Coerce(int),
        vol.Optional("active_power_returned_l3_w"): vol.Coerce(int),
        vol.Optional("gas_total_m3"): vol.Coerce(float),
        vol.Optional("tariff_indicator"): vol.In([1, 2]),
        vol.Optional("timestamp"): cv.string,
    }
)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Vertaal entry-schema v1 (`p1_enabled` boolean) → v2 (`p1_mode` enum)."""
    if entry.version >= 2:
        return True

    new_data = {**entry.data}
    new_options = {**entry.options}

    def _get(key, default=None):
        return entry.options.get(key, entry.data.get(key, default))

    # Lege DSMR-config + p1_enabled=True → "none" (push-mode zou toch niet werken).
    has_dsmr_sensors = bool(
        _get(CONF_P1_CONSUMPTION) and _get(CONF_P1_DELIVERY) and _get(CONF_P1_POWER)
    )
    if _get(CONF_P1_ENABLED, False) and has_dsmr_sensors:
        mode = P1_MODE_PUSH
    else:
        mode = P1_MODE_NONE

    if CONF_P1_MODE not in new_options and CONF_P1_MODE not in new_data:
        new_data[CONF_P1_MODE] = mode

    hass.config_entries.async_update_entry(
        entry, data=new_data, options=new_options, version=2
    )
    _LOGGER.info("Slimhuys-entry %s gemigreerd naar v2 (p1_mode=%s)", entry.entry_id, mode)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    session = async_get_clientsession(hass)

    base_url = entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL)
    api_key = entry.data[CONF_API_KEY]
    supplier = entry.options.get(CONF_SUPPLIER, entry.data.get(CONF_SUPPLIER, DEFAULT_SUPPLIER))
    mode = entry.options.get(CONF_P1_MODE, entry.data.get(CONF_P1_MODE, P1_MODE_NONE))

    client = SlimHuysClient(session, base_url, api_key)
    coordinator = SlimHuysCoordinator(hass, client, supplier)
    await coordinator.async_config_entry_first_refresh()

    # Dagtotalen/-kosten staan los van de P1-mode: ook een push-mode-huis
    # (geen live-coordinator) heeft een dagrekening. `async_refresh` i.p.v.
    # `async_config_entry_first_refresh` zodat een hapering op dit endpoint
    # de prijssensoren niet meesleurt — die zijn de kern van de integratie.
    usage_coordinator = SlimHuysUsageCoordinator(hass, client)
    await usage_coordinator.async_refresh()

    live_coordinator: SlimHuysLiveCoordinator | None = None
    if mode == P1_MODE_PULL:
        poll_fallback = bool(entry.options.get(
            CONF_PULL_POLL_FALLBACK,
            entry.data.get(CONF_PULL_POLL_FALLBACK, DEFAULT_PULL_POLL_FALLBACK),
        ))
        probe_at_setup = bool(entry.options.get(
            CONF_PULL_PROBE_AT_SETUP,
            entry.data.get(CONF_PULL_PROBE_AT_SETUP, DEFAULT_PULL_PROBE_AT_SETUP),
        ))
        live_coordinator = SlimHuysLiveCoordinator(
            hass, client,
            poll_fallback_enabled=poll_fallback,
            probe_at_setup=probe_at_setup,
        )
        await live_coordinator.async_probe()

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {
        "client": client,
        "coordinator": coordinator,
        "usage_coordinator": usage_coordinator,
        "live_coordinator": live_coordinator,
        "supplier": supplier,
        "mode": mode,
        "p1_unsub": None,
        "p1_pending_unsub": None,
        "p1_timer_unsub": None,
        "battery_unsub": None,
        "battery_pending_unsub": None,
        "battery_timer_unsub": None,
        "solar_unsub": None,
        "solar_pending_unsub": None,
        "solar_timer_unsub": None,
        "charger_unsub": None,
        "charger_pending_unsub": None,
        "charger_timer_unsub": None,
        "appliance_unsub": None,
        "appliance_timer_unsub": None,
        "heatpump_timer_unsub": None,
        "heatpump_daily_unsub": None,
        "heatpump_daily_timer_unsub": None,
        "heatpump_daily_safety_unsub": None,
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    # Prijzen ophalen op :00, :05, … (+ vaste offset per installatie), zodat
    # elke kwartierwissel direct een nieuwe `huidige_prijs` oplevert.
    @callback
    def _price_tick(_now) -> None:
        hass.async_create_task(coordinator.async_request_refresh())

    entry.async_on_unload(
        async_track_utc_time_change(
            hass,
            _price_tick,
            minute=list(POLL_MINUTES),
            second=poll_offset_seconds(entry.entry_id),
        )
    )

    if live_coordinator is not None:
        await live_coordinator.async_start()

    if mode == P1_MODE_PUSH:
        # P1-auto-push: state-change-driven (event-driven ipv polling).
        _maybe_start_p1_push(hass, entry)

    # Batterij-push staat los van de P1-mode — ook een pull- of none-huis kan
    # een thuisbatterij hebben die HA wél ziet en SlimHuys niet.
    _maybe_start_battery_push(hass, entry)

    # Idem voor de zonnepanelen: SlimHuys kent opwek alleen uit een
    # cloud-koppeling met de omvormer, en die bestaat niet voor elk merk.
    _maybe_start_solar_push(hass, entry)

    # En voor laadpalen zonder publieke cloud-API (Peblar, Alfen, …).
    _maybe_start_charger_push(hass, entry)

    # Losse apparaten (stekkers met energiemeting) — alleen wat de gebruiker
    # zelf in de opties koos.
    _maybe_start_appliance_push(hass, entry)

    # Warmtepomp (volledig of hybride): meten, niet sturen.
    _maybe_start_heatpump_push(hass, entry)

    # Dagcijfers van de fabrikant (myVAILLANT) bij dezelfde warmtepomp.
    _maybe_start_heatpump_daily_push(hass, entry)

    # Service push_reading: voor users die liever zelf via automation pushen
    if not hass.services.has_service(DOMAIN, SERVICE_PUSH_READING):
        async def _push_reading(call: ServiceCall) -> None:
            data = PUSH_READING_SCHEMA(dict(call.data))
            payload = {
                "timestamp": data.get("timestamp") or _now_iso(),
                "consumption_kwh_total": data["consumption_kwh_total"],
                "delivered_kwh_total": data["delivered_kwh_total"],
                "active_power_w": data["active_power_w"],
                "active_power_returned_w": data.get("active_power_returned_w", 0),
            }
            optional_keys = (
                "voltage_l1", "voltage_l2", "voltage_l3",
                "current_l1_a", "current_l2_a", "current_l3_a",
                "active_power_l1_w", "active_power_l2_w", "active_power_l3_w",
                "active_power_returned_l1_w", "active_power_returned_l2_w", "active_power_returned_l3_w",
                "gas_total_m3", "tariff_indicator",
            )
            for opt in optional_keys:
                if opt in data:
                    payload[opt] = data[opt]

            entries = list(hass.data[DOMAIN].values())
            if not entries:
                raise HomeAssistantError("No SlimHuys integration configured")
            cli: SlimHuysClient = entries[0]["client"]
            try:
                await cli.push_readings([payload])
            except SlimHuysApiError as err:
                raise HomeAssistantError(f"SlimHuys push failed: {err}") from err

        # Alleen beheerders: de service schrijft meterstanden in het huis
        # (met de API-key van de integratie). Een gewone HA-gebruiker of een
        # dashboard-account mag dat niet.
        async_register_admin_service(
            hass, DOMAIN, SERVICE_PUSH_READING, _push_reading, schema=PUSH_READING_SCHEMA
        )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    state = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    if state.get("p1_unsub"):
        state["p1_unsub"]()
    if state.get("p1_pending_unsub"):
        state["p1_pending_unsub"]()
    if state.get("p1_timer_unsub"):
        state["p1_timer_unsub"]()
    if state.get("battery_unsub"):
        state["battery_unsub"]()
    if state.get("battery_pending_unsub"):
        state["battery_pending_unsub"]()
    if state.get("battery_timer_unsub"):
        state["battery_timer_unsub"]()
    if state.get("solar_unsub"):
        state["solar_unsub"]()
    if state.get("solar_pending_unsub"):
        state["solar_pending_unsub"]()
    if state.get("solar_timer_unsub"):
        state["solar_timer_unsub"]()
    for key in (
        "charger_unsub", "charger_pending_unsub", "charger_timer_unsub",
        "appliance_unsub", "appliance_timer_unsub", "heatpump_timer_unsub",
        "heatpump_daily_unsub", "heatpump_daily_timer_unsub", "heatpump_daily_safety_unsub",
    ):
        if state.get(key):
            state[key]()
    live: SlimHuysLiveCoordinator | None = state.get("live_coordinator")
    if live is not None:
        await live.async_stop()

    # Meldingen horen bij een draaiende push. Bij unload weten we niet meer of
    # het conflict nog bestaat, dus trekken we ze in; blijkt het er nog te zijn,
    # dan zet de eerste push na de reload 'm meteen terug. Andersom zou een
    # verwijderde integratie een melding achterlaten die niemand meer kwijtraakt.
    # async_delete_issue op een onbekend id is een no-op.
    for key in (
        "ambiguous_battery", "solar_source_conflict",
        "ambiguous_heat_pump", "heat_pump_auth",
        p1_push.ISSUE_REFUSED, p1_push.ISSUE_SENSORS_UNAVAILABLE,
    ):
        ir.async_delete_issue(hass, DOMAIN, f"{key}_{entry.entry_id}")

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if not hass.data[DOMAIN] and hass.services.has_service(DOMAIN, SERVICE_PUSH_READING):
            hass.services.async_remove(DOMAIN, SERVICE_PUSH_READING)
    return unload_ok


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ConfigEntry, device: DeviceEntry
) -> bool:
    """Laat HA een batterij-device opruimen dat SlimHuys niet meer kent.

    Zonder deze hook biedt HA op een device-pagina geen verwijderknop aan.
    Elke batterij is een eigen device (zie `_BatteryBaseSensor.device_info`),
    en die bleef na het verwijderen van de batterij op slimhuys.nl als wees in
    het register achter: de entities worden niet meer aangemaakt, maar device
    én registry-rijen blijven staan tot je ze stuk voor stuk weghaalt.
    """
    prefix = f"{entry.entry_id}_battery_"
    battery_ids = {
        identifier[len(prefix):]
        for domain, identifier in device.identifiers
        if domain == DOMAIN and identifier.startswith(prefix)
    }
    if not battery_ids:
        # Het hoofddevice (prijzen, verbruik, P1) hoort bij de entry zelf; wie
        # daar vanaf wil verwijdert de integratie, niet het apparaat.
        return False

    state = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    live: SlimHuysLiveCoordinator | None = state.get("live_coordinator")
    if live is None:
        # Geen pull-mode (meer) — het sensor-platform maakt sowieso geen
        # batterij-entities aan, dus wat er nog staat kan alleen een wees zijn.
        return True

    # Zelfde bron als waaruit het sensor-platform de entities bouwt, zodat de
    # regel leesbaar blijft: verwijderbaar precies wanneer er na een reload
    # geen entities meer voor zouden komen. Weigeren zolang SlimHuys de
    # batterij nog kent, want dan staat het device er bij de volgende reload
    # gewoon weer — en een knop die niets blijvends doet is erger dan geen knop.
    known = {b["id"] for b in live.batteries if b.get("id")}
    return not (battery_ids & known)


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _own_entity_ids(hass: HomeAssistant) -> set[str]:
    """Entiteiten van deze integratie zelf (prijzen, dagcijfers, pull-sensoren)."""
    return {
        e.entity_id for e in er.async_get(hass).entities.values()
        if e.platform == DOMAIN
    }


def _source_getter(hass: HomeAssistant, entry: ConfigEntry, label: str):
    """`_get` voor een push: leest options→data, maar nooit een eigen sensor.

    Een sensor van SlimHuys zelf als bron is een kringloop: data van SlimHuys
    gaat terug naar SlimHuys (in pull-modus maakt de integratie bijvoorbeeld
    zelf batterijsensoren aan). Zo'n keuze telt als niet ingesteld, met één
    waarschuwing per sensor in het log. Zie ook `p1_push.drop_own_entities`.
    """
    own = _own_entity_ids(hass)
    warned: set[str] = set()

    def _warn(entity_id: str) -> None:
        if entity_id not in warned:
            warned.add(entity_id)
            _LOGGER.warning(
                "%s-push: %s is een sensor van SlimHuys zelf en wordt als bron "
                "genegeerd. Kies via Configureren een andere sensor, of laat het "
                "veld leeg.",
                label, entity_id,
            )

    def _get(key, default=None):
        value = entry.options.get(key, entry.data.get(key, default))
        if isinstance(value, str) and value in own:
            _warn(value)
            return None
        return value

    _get.own = own  # type: ignore[attr-defined]
    _get.warn = _warn  # type: ignore[attr-defined]
    return _get


def _maybe_start_p1_push(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Subscribe op state-change-events van de gekozen DSMR-sensors.

    Pre-v0.3.0 deed dit met een vast polling-interval. Probleem: tussen
    polls werden meter-updates gemist (DSMR pusht ~1Hz, polling op 5s
    miste 4 metingen) én er werden onnodig pushes gedaan tijdens stabiele
    perioden. State-change is event-driven: trigger zodra de meter een
    nieuwe waarde publiceert, met een throttle om de upstream-API niet
    sneller te raken dan de configured push-interval.
    """
    def _get(key, default=None):
        return entry.options.get(key, entry.data.get(key, default))

    enabled = _get(CONF_P1_ENABLED, False)
    # Clamp: een entry kan een waarde buiten het schema-bereik bevatten
    # (handmatig bewerkte .storage, of een oudere grens dan de huidige).
    interval = max(
        MIN_P1_INTERVAL,
        min(MAX_P1_INTERVAL, int(_get(CONF_P1_INTERVAL, DEFAULT_P1_INTERVAL))),
    )

    # Eigen SlimHuys-sensoren als bron zijn een kringloop (zie
    # `p1_push.drop_own_entities`); die tellen als niet ingesteld.
    own = _own_entity_ids(hass)
    src, dropped = p1_push.drop_own_entities(
        {key: _get(key) for key in (
            CONF_P1_CONSUMPTION, CONF_P1_DELIVERY,
            CONF_P1_CONSUMPTION_T2, CONF_P1_DELIVERY_T2, CONF_P1_POWER,
            CONF_P1_VOLTAGE_L1, CONF_P1_VOLTAGE_L2, CONF_P1_VOLTAGE_L3,
            CONF_P1_CURRENT_L1, CONF_P1_CURRENT_L2, CONF_P1_CURRENT_L3,
            CONF_P1_POWER_L1, CONF_P1_POWER_L2, CONF_P1_POWER_L3,
            CONF_P1_POWER_RETURNED, CONF_P1_POWER_RETURNED_L1,
            CONF_P1_POWER_RETURNED_L2, CONF_P1_POWER_RETURNED_L3, CONF_P1_GAS,
        )},
        own,
    )
    if enabled and dropped:
        _LOGGER.warning(
            "P1-push: %s is een sensor van SlimHuys zelf en wordt als bron "
            "genegeerd. Kies via Configureren de sensor van je meter, of laat "
            "het veld leeg.",
            ", ".join(dropped),
        )

    consumption = src[CONF_P1_CONSUMPTION]
    # Teruglevering is optioneel (v1.23.0): zonder sensor gaat er 0 mee. Een
    # HomeWizard die nooit heeft teruggeleverd publiceert geen `energy_export`.
    delivery = src[CONF_P1_DELIVERY]
    consumption_t2 = src[CONF_P1_CONSUMPTION_T2]
    delivery_t2 = src[CONF_P1_DELIVERY_T2]
    power = src[CONF_P1_POWER]

    if not (enabled and consumption and power):
        return

    voltage_l1 = src[CONF_P1_VOLTAGE_L1]
    voltage_l2 = src[CONF_P1_VOLTAGE_L2]
    voltage_l3 = src[CONF_P1_VOLTAGE_L3]
    current_l1 = src[CONF_P1_CURRENT_L1]
    current_l2 = src[CONF_P1_CURRENT_L2]
    current_l3 = src[CONF_P1_CURRENT_L3]
    power_l1 = src[CONF_P1_POWER_L1]
    power_l2 = src[CONF_P1_POWER_L2]
    power_l3 = src[CONF_P1_POWER_L3]
    power_returned = src[CONF_P1_POWER_RETURNED]
    power_returned_l1 = src[CONF_P1_POWER_RETURNED_L1]
    power_returned_l2 = src[CONF_P1_POWER_RETURNED_L2]
    power_returned_l3 = src[CONF_P1_POWER_RETURNED_L3]
    gas = src[CONF_P1_GAS]

    state = hass.data[DOMAIN][entry.entry_id]
    client: SlimHuysClient = state["client"]
    # Mutable closure-state. last_attempt telt vanaf de póging, niet vanaf de
    # geslaagde push: anders consumeert een mislukte call geen window en blijft
    # elke state-change direct opnieuw vuren.
    push_state: dict[str, Any] = {
        "last_attempt": 0.0,
        "failures": 0,
        "in_flight": False,
        # "auth" | "rejected" | None — welke weigering de melding nu toont.
        "refused": None,
        "refused_reason": None,
    }
    refused_issue = f"{p1_push.ISSUE_REFUSED}_{entry.entry_id}"
    unavailable_issue = f"{p1_push.ISSUE_SENSORS_UNAVAILABLE}_{entry.entry_id}"
    unavailable = p1_push.UnavailableTracker()
    # Verplichte registers (tarief 2 alleen als gekozen): is er één van
    # onleesbaar, dan gaat er niets de deur uit.
    required = [e for e in (consumption, consumption_t2, delivery, delivery_t2, power) if e]

    def _current_interval() -> float:
        """Configured interval, verdubbeld per opeenvolgende fout.

        Een sleutel die SlimHuys weigert wordt niet vanzelf beter: dan het
        trage blocked-interval, net als bij batterij en warmtepomp.
        """
        if push_state["refused"] == "auth":
            return PUSH_BLOCKED_RETRY_INTERVAL
        if not push_state["failures"]:
            return float(interval)
        return min(interval * 2 ** push_state["failures"], PUSH_BACKOFF_MAX_INTERVAL)

    def _read_float(entity_id: str | None) -> float | None:
        if not entity_id:
            return None
        s = hass.states.get(entity_id)
        if not s or s.state in ("unknown", "unavailable", None):
            return None
        try:
            return float(s.state)
        except (ValueError, TypeError):
            return None

    def _read_energy_kwh(entity_id: str | None) -> float | None:
        """Meterstand naar kWh — een template-sensor kan Wh of MWh leveren.

        Zelfde val als bij de batterij-tellers: ongewijzigd doorsturen zet er
        een factor 1000 naast, en de server leest deze velden als kWh.
        """
        if not entity_id:
            return None
        s = hass.states.get(entity_id)
        if not s or s.state in ("unknown", "unavailable", None):
            return None
        try:
            value = float(s.state)
        except (ValueError, TypeError):
            return None
        unit = (s.attributes.get("unit_of_measurement") or "").lower()
        if unit in ("wh", "watt-hour", "watthour"):
            value /= 1000
        elif unit in ("mwh", "megawatt-hour"):
            value *= 1000
        return round(value, 3)

    def _read_power_w(entity_id: str | None) -> int | None:
        """Power-sensor kan W of kW zijn — detecteer via unit."""
        if not entity_id:
            return None
        s = hass.states.get(entity_id)
        if not s or s.state in ("unknown", "unavailable", None):
            return None
        try:
            value = float(s.state)
        except (ValueError, TypeError):
            return None
        unit = (s.attributes.get("unit_of_measurement") or "").lower()
        if unit in ("kw", "kilowatt"):
            value *= 1000
        return int(round(value))

    @callback
    def _check_sensors(_now=None) -> bool:
        """Melding bij verplichte sensoren die blijvend onleesbaar zijn.

        Geeft True als alles leesbaar is. Draait bij elke push-poging én op
        een eigen timer: een sensor die `unavailable` blijft vuurt zelf geen
        state-changes meer, dus zonder timer zou de melding nooit komen.
        """
        states = {}
        for eid in required:
            s = hass.states.get(eid)
            states[eid] = s.state if s else None
        bad = p1_push.unreadable_sensors(states)
        if unavailable.update(bad, monotonic()):
            ir.async_create_issue(
                hass,
                DOMAIN,
                unavailable_issue,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=p1_push.ISSUE_SENSORS_UNAVAILABLE,
                translation_placeholders={"entities": ", ".join(bad)},
            )
        elif not bad:
            ir.async_delete_issue(hass, DOMAIN, unavailable_issue)
        return not bad

    def _clear_refused() -> None:
        if push_state["refused"]:
            ir.async_delete_issue(hass, DOMAIN, refused_issue)
            _LOGGER.info("SlimHuys accepteert de P1-push weer; de melding is ingetrokken.")
            push_state["refused"] = None
            push_state["refused_reason"] = None

    def _refuse(kind: str, err: SlimHuysApiError) -> None:
        reason = p1_push.server_reason(str(err))
        if (kind, reason) != (push_state["refused"], push_state["refused_reason"]):
            _LOGGER.error(
                "SlimHuys weigert de P1-push (HTTP %s): %s. Zie Instellingen → "
                "Reparaties.",
                err.status, reason,
            )
            ir.async_create_issue(
                hass,
                DOMAIN,
                refused_issue,
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key=p1_push.ISSUE_REFUSED,
                translation_placeholders={
                    "status": str(err.status),
                    "reason": reason,
                },
                learn_more_url="https://slimhuys.nl/app/account?tab=api",
            )
        else:
            _LOGGER.debug("P1-push nog steeds geweigerd: %s", err)
        push_state["refused"] = kind
        push_state["refused_reason"] = reason

    async def _do_push(_now=None) -> None:
        state["p1_pending_unsub"] = None
        if push_state["in_flight"]:
            # Een DSMR-telegram werkt alle entities in dezelfde tick bij; zonder
            # deze guard start elk van die events een eigen POST.
            return
        _check_sensors()
        # Meter zonder totaalstand: tarief 1 + tarief 2. Is er één van de
        # twee onleesbaar, dan geen push (zie `sum_registers`).
        c_total = sum_registers([
            _read_energy_kwh(e) for e in (consumption, consumption_t2) if e
        ])
        # Geen teruglevering ingesteld: lege lijst → 0.0. De server ziet dan
        # een stand die nooit oploopt, wat klopt bij een huis zonder opwek.
        d_total = sum_registers([
            _read_energy_kwh(e) for e in (delivery, delivery_t2) if e
        ])
        p_w = _read_power_w(power)
        if c_total is None or d_total is None or p_w is None:
            return  # essential fields missen; niets doorzetten

        payload: dict[str, Any] = {
            "timestamp": _now_iso(),
            "consumption_kwh_total": c_total,
            "delivered_kwh_total": d_total,
            "active_power_w": p_w,
            # Tegenhanger-register van active_power_w. Niet geconfigureerd
            # (of even onleesbaar) -> 0, zoals het vóór v1.7.0 altijd ging.
            "active_power_returned_w": _read_power_w(power_returned) or 0,
        }
        # Optionele velden — alleen toevoegen als de sensor configured is
        # én een leesbare waarde heeft. Anders leveren we niets op die key.
        optional_floats = {
            "voltage_l1": voltage_l1, "voltage_l2": voltage_l2, "voltage_l3": voltage_l3,
            "current_l1_a": current_l1, "current_l2_a": current_l2, "current_l3_a": current_l3,
            "gas_total_m3": gas,
        }
        for key, eid in optional_floats.items():
            v = _read_float(eid)
            if v is not None:
                payload[key] = v

        optional_powers = {
            "active_power_l1_w": power_l1,
            "active_power_l2_w": power_l2,
            "active_power_l3_w": power_l3,
            "active_power_returned_l1_w": power_returned_l1,
            "active_power_returned_l2_w": power_returned_l2,
            "active_power_returned_l3_w": power_returned_l3,
        }
        for key, eid in optional_powers.items():
            v = _read_power_w(eid)
            if v is not None:
                payload[key] = v

        push_state["in_flight"] = True
        push_state["last_attempt"] = monotonic()
        try:
            await client.push_readings([payload])
            _clear_refused()
            if push_state["failures"]:
                _LOGGER.debug("SlimHuys auto-push hersteld na %d fouten", push_state["failures"])
                push_state["failures"] = 0
        except SlimHuysApiError as err:
            # Tot v1.21.0 ging elke fout alleen naar het debuglog. Een storing
            # (5xx, timeout) mag stil blijven, die gaat vanzelf over. Een
            # weigering (sleutel ongeldig, niet aan een huis gekoppeld, alleen
            # leesrecht, ongeldige meting) niet: die lost alleen de gebruiker
            # op, dus hoort die in Reparaties te staan.
            outcome = p1_push.classify_error(err.status, str(err))
            if outcome != "transient":
                _refuse(outcome, err)
            push_state["failures"] = min(push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES)
            _LOGGER.debug(
                "SlimHuys auto-push faalde (poging %d, volgende over %.0fs): %s",
                push_state["failures"], _current_interval(), err,
            )
        except Exception as err:  # noqa: BLE001
            push_state["failures"] = min(push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES)
            _LOGGER.warning("Onverwachte fout in P1-push: %s", err)
        finally:
            push_state["in_flight"] = False

    @callback
    def _on_state_change(_event) -> None:
        if push_state["in_flight"] or state.get("p1_pending_unsub") is not None:
            # Er loopt al een push of er staat er al één gepland voor dit
            # window; de meter stuurt binnen een seconde toch een nieuw
            # telegram, dus dit event laten vallen kost niets.
            return
        window = _current_interval()
        elapsed = monotonic() - push_state["last_attempt"]
        if elapsed >= window:
            # Genoeg tijd verstreken sinds laatste poging — flush direct.
            hass.async_create_task(_do_push())
        else:
            # Te kort geleden — schedule één push voor het einde van het
            # window. Verdere state-changes binnen dit window worden gemerged
            # (de _do_push leest gewoon de nieuwste states).
            delay = max(0.1, window - elapsed)
            state["p1_pending_unsub"] = async_call_later(hass, delay, _do_push)

    sensors_to_watch = [s for s in (
        consumption, delivery, power,
        voltage_l1, voltage_l2, voltage_l3,
        current_l1, current_l2, current_l3,
        power_l1, power_l2, power_l3,
        power_returned, power_returned_l1, power_returned_l2, power_returned_l3,
        gas,
    ) if s]

    state["p1_unsub"] = async_track_state_change_event(
        hass, sensors_to_watch, _on_state_change
    )
    # Vangnet voor de sensormelding: een sensor die `unavailable` blijft
    # stuurt geen events, en zonder events komt `_do_push` niet langs.
    state["p1_timer_unsub"] = async_track_time_interval(
        hass, _check_sensors, timedelta(minutes=1)
    )


def _maybe_start_battery_push(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Thuisbatterij → `POST /v1/me/battery/readings`, state-change-driven.

    Zelfde throttle/backoff-patroon als `_maybe_start_p1_push`, maar met een
    eigen window: een omvormer publiceert veel trager dan een 1 Hz-P1-bridge,
    dus de ondergrens is 5s in plaats van 1s.
    """
    _get = _source_getter(hass, entry, "batterij")

    if not _get(CONF_BATTERY_ENABLED, False):
        return

    soc = _get(CONF_BATTERY_SOC)
    power = _get(CONF_BATTERY_POWER)
    charge_power = _get(CONF_BATTERY_CHARGE_POWER)
    discharge_power = _get(CONF_BATTERY_DISCHARGE_POWER)
    if not soc or not (power or charge_power or discharge_power):
        _LOGGER.warning(
            "Batterij-push staat aan maar mist SoC- of vermogenssensor; overgeslagen"
        )
        return

    invert = bool(_get(CONF_BATTERY_INVERT_POWER, False))
    charged_total = _get(CONF_BATTERY_CHARGED_TOTAL)
    discharged_total = _get(CONF_BATTERY_DISCHARGED_TOTAL)
    mode_entity = _get(CONF_BATTERY_MODE)
    temp = _get(CONF_BATTERY_TEMP)
    pv_power = _get(CONF_BATTERY_PV_POWER)
    interval = max(
        MIN_BATTERY_INTERVAL,
        min(MAX_BATTERY_INTERVAL, int(_get(CONF_BATTERY_INTERVAL, DEFAULT_BATTERY_INTERVAL))),
    )

    # Metadata mag bij elke push mee — de API schrijft 'm alleen weg als er
    # iets verandert. `external_id` gaat altijd mee als 'ie ingevuld is: dat
    # is wat straks een tweede batterij van de eerste onderscheidt, en een
    # push mét serienummer adopteert de bestaande rij zonder.
    battery_meta = {
        key: value
        for key, value in (
            ("external_id", _get(CONF_BATTERY_EXTERNAL_ID)),
            ("name", _get(CONF_BATTERY_NAME)),
            ("brand", _get(CONF_BATTERY_BRAND)),
            ("model", _get(CONF_BATTERY_MODEL)),
            ("capacity_kwh", _get(CONF_BATTERY_CAPACITY)),
        )
        if value not in (None, "")
    }

    state = hass.data[DOMAIN][entry.entry_id]
    client: SlimHuysClient = state["client"]
    # Per entry gesuffixt: twee huizen in één HA-installatie zijn twee
    # entries, en die moeten elk hun eigen repairs-melding kunnen hebben.
    issue_id = f"ambiguous_battery_{entry.entry_id}"
    push_state: dict[str, Any] = {
        "last_attempt": 0.0, "failures": 0, "in_flight": False, "blocked": None,
    }

    def _current_interval() -> float:
        if push_state["blocked"]:
            return PUSH_BLOCKED_RETRY_INTERVAL
        if not push_state["failures"]:
            return float(interval)
        return min(interval * 2 ** push_state["failures"], PUSH_BACKOFF_MAX_INTERVAL)

    def _elapsed() -> float:
        """Tijd sinds de vorige poging; `inf` als er nog geen is geweest.

        `last_attempt` begint op 0.0 en `monotonic()` telt niet vanaf een vast
        nulpunt — vlak na een herstart is `monotonic() - 0.0` klein genoeg om
        als "zojuist gepusht" te lezen, waardoor de eerste push een heel
        interval bleef liggen. Expliciet op "nog nooit" testen in plaats van
        op een klok-epoch vertrouwen.
        """
        if not push_state["last_attempt"]:
            return float("inf")
        return monotonic() - push_state["last_attempt"]

    def _read_float(entity_id: str | None) -> float | None:
        if not entity_id:
            return None
        s = hass.states.get(entity_id)
        if not s or s.state in ("unknown", "unavailable", None):
            return None
        try:
            return float(s.state)
        except (ValueError, TypeError):
            return None

    def _read_power_w(entity_id: str | None) -> int | None:
        if not entity_id:
            return None
        s = hass.states.get(entity_id)
        if not s or s.state in ("unknown", "unavailable", None):
            return None
        try:
            value = float(s.state)
        except (ValueError, TypeError):
            return None
        unit = (s.attributes.get("unit_of_measurement") or "").lower()
        if unit in ("kw", "kilowatt"):
            value *= 1000
        return int(round(value))

    def _read_energy_kwh(entity_id: str | None) -> float | None:
        """Cumulatieve teller naar kWh. Wh en MWh komen allebei voor.

        Deye- en Growatt-integraties publiceren `total_battery_charge` vaak
        in Wh. Die ongewijzigd als kWh doorsturen blaast het laden met een
        factor 1000 op, en omdat de server primair de teller-delta gebruikt
        staat er dan 11 kWh in een kwartier waarin de batterij op 50 W stond.
        """
        if not entity_id:
            return None
        s = hass.states.get(entity_id)
        if not s or s.state in ("unknown", "unavailable", None):
            return None
        try:
            value = float(s.state)
        except (ValueError, TypeError):
            return None
        unit = (s.attributes.get("unit_of_measurement") or "").lower()
        if unit in ("wh", "watt-hour", "watthour"):
            value /= 1000
        elif unit in ("mwh", "megawatt-hour"):
            value *= 1000
        return round(value, 3)

    def _signed_power_w() -> int | None:
        """API-conventie: positief = laden.

        Twee bronvormen. Eén signed sensor (GoodWe, Deye) — met een optionele
        omkering, want HA-integraties zijn het niet eens over welke kant
        positief is. Of twee altijd-positieve sensoren, die we hier tot één
        signed waarde verrekenen.
        """
        if power:
            value = _read_power_w(power)
            if value is None:
                return None
            return -value if invert else value

        charging = _read_power_w(charge_power)
        discharging = _read_power_w(discharge_power)
        if charging is None and discharging is None:
            return None
        return (charging or 0) - (discharging or 0)

    async def _do_push(_now=None) -> None:
        state["battery_pending_unsub"] = None
        if push_state["in_flight"]:
            return

        soc_pct = _read_float(soc)
        power_w = _signed_power_w()
        if soc_pct is None or power_w is None:
            return  # verplichte velden ontbreken; niets doorzetten

        payload: dict[str, Any] = {
            "timestamp": _now_iso(),
            "soc_pct": round(soc_pct, 2),
            "power_w": power_w,
        }
        for key, eid in (
            ("charged_kwh_total", charged_total),
            ("discharged_kwh_total", discharged_total),
        ):
            value = _read_energy_kwh(eid)
            if value is not None:
                payload[key] = value
        temp_c = _read_float(temp)
        if temp_c is not None:
            payload["temp_c"] = temp_c
        pv = _read_power_w(pv_power)
        if pv is not None:
            payload["pv_power_w"] = pv
        if mode_entity:
            mode_state = hass.states.get(mode_entity)
            if mode_state and mode_state.state not in ("unknown", "unavailable", None):
                payload["mode"] = str(mode_state.state)[:24]

        push_state["in_flight"] = True
        push_state["last_attempt"] = monotonic()
        try:
            await client.push_battery_readings([payload], battery_meta or None)
            if push_state["blocked"]:
                ir.async_delete_issue(hass, DOMAIN, push_state["blocked"])
                _LOGGER.info(
                    "SlimHuys accepteert de batterij-push weer; de melding "
                    "is ingetrokken."
                )
                push_state["blocked"] = None
            if push_state["failures"]:
                _LOGGER.debug(
                    "SlimHuys batterij-push hersteld na %d fouten", push_state["failures"]
                )
                push_state["failures"] = 0
        except SlimHuysApiError as err:
            # 422 ambiguous-battery is geen storing maar een configuratiefout:
            # meerdere batterijen in het huis en geen serienummer om ze uit
            # elkaar te houden. Op push-tempo blijven retryen kost elke
            # state-change een mislukte POST, dus vallen we terug op het
            # blocked-interval. Tot v1.11.3 stopte de push hier definitief —
            # maar de fix (serienummer invullen, of de oude batterij
            # verwijderen op slimhuys.nl) gebeurt buiten HA, en daarna bleef
            # de push dood tot iemand de integratie herlaadde. Zonder signaal
            # in de UI, want een ERROR-regel in het log ziet niemand.
            if "ambiguous-battery" in str(err):
                if not push_state["blocked"]:
                    _LOGGER.error(
                        "SlimHuys kent meerdere batterijen voor dit huis en kan deze "
                        "push niet toewijzen. Vul het serienummer (external_id) in bij "
                        "de SlimHuys-opties, of verwijder de oude batterij op "
                        "slimhuys.nl; er volgt elke %d minuten een nieuwe poging.",
                        int(PUSH_BLOCKED_RETRY_INTERVAL // 60),
                    )
                else:
                    _LOGGER.debug("Batterij-push nog steeds geblokkeerd: %s", err)
                push_state["blocked"] = issue_id
                ir.async_create_issue(
                    hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="ambiguous_battery",
                    learn_more_url="https://slimhuys.nl/app/batterij",
                )
                return
            push_state["failures"] = min(push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES)
            _LOGGER.debug(
                "SlimHuys batterij-push faalde (poging %d, volgende over %.0fs): %s",
                push_state["failures"], _current_interval(), err,
            )
        except Exception as err:  # noqa: BLE001
            push_state["failures"] = min(push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES)
            _LOGGER.warning("Onverwachte fout in batterij-push: %s", err)
        finally:
            push_state["in_flight"] = False

    @callback
    def _on_state_change(_event) -> None:
        if (
            push_state["in_flight"]
            or state.get("battery_pending_unsub") is not None
        ):
            return
        window = _current_interval()
        elapsed = _elapsed()
        if elapsed >= window:
            hass.async_create_task(_do_push())
        else:
            delay = max(0.1, window - elapsed)
            state["battery_pending_unsub"] = async_call_later(hass, delay, _do_push)

    async def _tick(_now) -> None:
        """Hartslag — push ook als er niets veranderd is.

        Anders dan bij P1 is state-change alleen niet genoeg. Een DSMR-meter
        publiceert ~1 Hz en verandert dus continu; een batterij die stilstaat
        op 64% en 0 W levert uren geen enkel state-change-event op. Zonder
        deze tick zou SlimHuys die batterij als `stale` en daarna
        `disconnected` zien, terwijl 'ie gewoon idle is — en "idle op 64%" is
        zelf ook informatie.

        De throttle-check blijft gelden, zodat een tick vlak na een
        state-change-push geen dubbele POST doet, en de backoff bij API-fouten
        gerespecteerd wordt.
        """
        if push_state["in_flight"]:
            return
        if _elapsed() < _current_interval():
            return
        await _do_push()

    sensors_to_watch = [e for e in (
        soc, power, charge_power, discharge_power,
        charged_total, discharged_total, mode_entity, temp, pv_power,
    ) if e]

    state["battery_unsub"] = async_track_state_change_event(
        hass, sensors_to_watch, _on_state_change
    )
    state["battery_timer_unsub"] = async_track_time_interval(
        hass, _tick, timedelta(seconds=interval)
    )


def _maybe_start_solar_push(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Zonnepanelen → `POST /v1/me/solar/readings`, state-change-driven.

    Zelfde throttle/backoff/hartslag-patroon als `_maybe_start_battery_push`.
    De hartslag is hier net zo hard nodig: een omvormer die 's nachts op 0 W
    staat levert uren geen state-change-event, en zonder tick zou SlimHuys
    het gat niet van een uitgevallen koppeling kunnen onderscheiden.
    """
    _get = _source_getter(hass, entry, "zonnepanelen")

    if not _get(CONF_SOLAR_ENABLED, False):
        return

    power = _get(CONF_SOLAR_POWER)
    total = _get(CONF_SOLAR_TOTAL)
    if not (power or total):
        _LOGGER.warning(
            "Zonnepanelen-push staat aan maar mist een vermogens- én een "
            "opwek-sensor; overgeslagen"
        )
        return

    interval = max(
        MIN_SOLAR_INTERVAL,
        min(MAX_SOLAR_INTERVAL, int(_get(CONF_SOLAR_INTERVAL, DEFAULT_SOLAR_INTERVAL))),
    )

    # Metadata mag bij elke push mee — de API schrijft 'm alleen weg als er
    # iets verandert. `external_id` onderscheidt straks een tweede installatie
    # (twee arrays op twee omvormers) van de eerste.
    station_meta = {
        key: value
        for key, value in (
            ("external_id", _get(CONF_SOLAR_EXTERNAL_ID)),
            ("name", _get(CONF_SOLAR_NAME)),
            ("capacity_kwp", _get(CONF_SOLAR_CAPACITY)),
        )
        if value not in (None, "")
    }

    state = hass.data[DOMAIN][entry.entry_id]
    client: SlimHuysClient = state["client"]
    # Per entry gesuffixt: twee huizen in één HA-installatie zijn twee
    # entries, en die moeten elk hun eigen repairs-melding kunnen hebben.
    issue_id = f"solar_source_conflict_{entry.entry_id}"
    push_state: dict[str, Any] = {
        "last_attempt": 0.0, "failures": 0, "in_flight": False, "blocked": None,
        "warned_energy_unit": False, "warned_stale": False,
    }

    def _current_interval() -> float:
        if push_state["blocked"]:
            return PUSH_BLOCKED_RETRY_INTERVAL
        if not push_state["failures"]:
            return float(interval)
        return min(interval * 2 ** push_state["failures"], PUSH_BACKOFF_MAX_INTERVAL)

    def _elapsed() -> float:
        """Tijd sinds de vorige poging; `inf` als er nog geen is geweest."""
        if not push_state["last_attempt"]:
            return float("inf")
        return monotonic() - push_state["last_attempt"]

    def _read_power_w(entity_id: str | None) -> int | None:
        if not entity_id:
            return None
        s = hass.states.get(entity_id)
        if not s or s.state in ("unknown", "unavailable", None):
            return None
        try:
            value = float(s.state)
        except (ValueError, TypeError):
            return None
        unit = (s.attributes.get("unit_of_measurement") or "").lower()
        if unit in ENERGY_UNITS:
            # Een opwek-teller in het vermogens-veld: een dagopbrengst van
            # 16386 Wh kwam als 16 kW binnen en bleef 's avonds staan.
            if not push_state["warned_energy_unit"]:
                _LOGGER.warning(
                    "%s is een energie-sensor (%s), geen vermogen; die wordt "
                    "niet als opwek-vermogen doorgestuurd. Kies in de "
                    "SlimHuys-opties een sensor in W of kW.",
                    entity_id, s.attributes.get("unit_of_measurement"),
                )
                push_state["warned_energy_unit"] = True
            return None
        if value and (dt_util.utcnow() - s.last_reported).total_seconds() > SOLAR_POWER_STALE_SECONDS:
            # Bevroren: de bron schrijft niet meer, maar de state staat nog op
            # een waarde. Een hangende omvormer-integratie gaf zo uren 1623 W
            # opwek door met een stilstaande teller. Een stilstaande 0 is wél
            # geloofwaardig — integraties die alleen bij een wijziging
            # schrijven laten die 's nachts gewoon staan.
            if not push_state["warned_stale"]:
                _LOGGER.warning(
                    "%s is al %d minuten niet bijgewerkt maar staat nog op %s; "
                    "die waarde wordt niet meer als opwek doorgestuurd tot de "
                    "sensor weer bijwerkt.",
                    entity_id, SOLAR_POWER_STALE_SECONDS // 60, s.state,
                )
                push_state["warned_stale"] = True
            return None
        push_state["warned_stale"] = False
        if unit in ("kw", "kilowatt"):
            value *= 1000
        elif unit in ("mw", "megawatt"):
            value *= 1_000_000
        return int(round(value))

    def _read_energy_kwh(entity_id: str | None) -> float | None:
        """Opwek-teller naar kWh. Wh en MWh komen allebei voor in het veld.

        Een teller in Wh is geen randgeval: veel omvormer-integraties
        publiceren `..._energy_total` in Wh, en die als kWh doorsturen zou de
        dagopbrengst met een factor 1000 opblazen.
        """
        if not entity_id:
            return None
        s = hass.states.get(entity_id)
        if not s or s.state in ("unknown", "unavailable", None):
            return None
        try:
            value = float(s.state)
        except (ValueError, TypeError):
            return None
        unit = (s.attributes.get("unit_of_measurement") or "").lower()
        if unit in ("wh", "watt-hour", "watthour"):
            value /= 1000
        elif unit in ("mwh", "megawatt-hour"):
            value *= 1000
        return round(value, 3)

    async def _do_push(_now=None) -> None:
        state["solar_pending_unsub"] = None
        if push_state["in_flight"]:
            return

        payload: dict[str, Any] = {"timestamp": _now_iso()}
        power_w = _read_power_w(power)
        if power_w is not None:
            payload["power_w"] = power_w
        produced = _read_energy_kwh(total)
        if produced is not None:
            payload["produced_kwh_total"] = produced
        if len(payload) == 1:
            return  # geen enkele meetwaarde beschikbaar; niets doorzetten

        push_state["in_flight"] = True
        push_state["last_attempt"] = monotonic()
        try:
            await client.push_solar_readings([payload], station_meta or None)
            if push_state["blocked"]:
                ir.async_delete_issue(hass, DOMAIN, push_state["blocked"])
                _LOGGER.info(
                    "SlimHuys accepteert de zonnepanelen-push weer; de "
                    "melding is ingetrokken."
                )
                push_state["blocked"] = None
            if push_state["failures"]:
                _LOGGER.debug(
                    "SlimHuys zonnepanelen-push hersteld na %d fouten",
                    push_state["failures"],
                )
                push_state["failures"] = 0
        except SlimHuysApiError as err:
            # 409 solar-source-conflict is geen storing maar een keuze die de
            # gebruiker moet maken: SlimHuys haalt de opwek al op bij de
            # omvormer-cloud, en twee bronnen voor dezelfde panelen tellen
            # dubbel. Zelfde redenering als bij ambiguous-battery hierboven:
            # terugvallen op het blocked-interval in plaats van definitief
            # stoppen, want de keuze wordt op slimhuys.nl gemaakt en de push
            # hoort daarna vanzelf weer aan te slaan.
            if "solar-source-conflict" in str(err):
                if not push_state["blocked"]:
                    _LOGGER.error(
                        "SlimHuys haalt de opwek van dit huis al op via een koppeling "
                        "met je omvormer. Twee bronnen tellen dubbel, dus deze push "
                        "wordt geweigerd. Koppel de omvormer los op slimhuys.nl als je "
                        "de opwek voortaan vanuit Home Assistant wilt sturen, of zet "
                        "deze push uit; er volgt elke %d minuten een nieuwe poging.",
                        int(PUSH_BLOCKED_RETRY_INTERVAL // 60),
                    )
                else:
                    _LOGGER.debug("Zonnepanelen-push nog steeds geblokkeerd: %s", err)
                push_state["blocked"] = issue_id
                ir.async_create_issue(
                    hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="solar_source_conflict",
                    learn_more_url="https://slimhuys.nl/app/integraties",
                )
                return
            push_state["failures"] = min(push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES)
            _LOGGER.debug(
                "SlimHuys zonnepanelen-push faalde (poging %d, volgende over %.0fs): %s",
                push_state["failures"], _current_interval(), err,
            )
        except Exception as err:  # noqa: BLE001
            push_state["failures"] = min(push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES)
            _LOGGER.warning("Onverwachte fout in zonnepanelen-push: %s", err)
        finally:
            push_state["in_flight"] = False

    @callback
    def _on_state_change(_event) -> None:
        if (
            push_state["in_flight"]
            or state.get("solar_pending_unsub") is not None
        ):
            return
        window = _current_interval()
        elapsed = _elapsed()
        if elapsed >= window:
            hass.async_create_task(_do_push())
        else:
            delay = max(0.1, window - elapsed)
            state["solar_pending_unsub"] = async_call_later(hass, delay, _do_push)

    async def _tick(_now) -> None:
        """Hartslag — push ook als er niets veranderd is.

        Zon staat 's nachts stil op 0 W en de teller blijft staan; dat levert
        uren geen state-change op. Zonder tick zou de API dat gat niet van een
        stukgelopen koppeling kunnen onderscheiden — én het eerste kwartier na
        zonsopgang mist z'n teller-baseline.
        """
        if push_state["in_flight"]:
            return
        if _elapsed() < _current_interval():
            return
        await _do_push()

    sensors_to_watch = [e for e in (power, total) if e]

    state["solar_unsub"] = async_track_state_change_event(
        hass, sensors_to_watch, _on_state_change
    )
    state["solar_timer_unsub"] = async_track_time_interval(
        hass, _tick, timedelta(seconds=interval)
    )


def _maybe_start_charger_push(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Laadpaal → `POST /v1/me/charger/readings`, state-change-driven.

    Zelfde throttle/backoff/hartslag-patroon als de zonnepanelen-push. Geen
    409-pad: een tweede bron voor dezelfde lader telt nergens dubbel, de API
    bewaart van een laadpaal alleen de laatste staat.
    """
    _get = _source_getter(hass, entry, "laadpaal")

    if not _get(CONF_CHARGER_ENABLED, False):
        return

    power = _get(CONF_CHARGER_POWER)
    status = _get(CONF_CHARGER_STATUS)
    plugged = _get(CONF_CHARGER_PLUGGED)
    session = _get(CONF_CHARGER_SESSION)
    total = _get(CONF_CHARGER_TOTAL)
    max_current = _get(CONF_CHARGER_MAX_CURRENT)
    if not (power or status):
        _LOGGER.warning(
            "Laadpaal-push staat aan maar mist een vermogens- én een "
            "status-entity; overgeslagen"
        )
        return

    interval = max(
        MIN_CHARGER_INTERVAL,
        min(MAX_CHARGER_INTERVAL, int(_get(CONF_CHARGER_INTERVAL, DEFAULT_CHARGER_INTERVAL))),
    )
    phases = int(_get(CONF_CHARGER_PHASES, DEFAULT_CHARGER_PHASES) or DEFAULT_CHARGER_PHASES)

    charger_meta = {
        key: value
        for key, value in (
            ("external_id", _get(CONF_CHARGER_EXTERNAL_ID)),
            ("name", _get(CONF_CHARGER_NAME)),
            ("brand", _get(CONF_CHARGER_BRAND)),
        )
        if value not in (None, "")
    }

    state = hass.data[DOMAIN][entry.entry_id]
    client: SlimHuysClient = state["client"]
    push_state: dict[str, Any] = {"last_attempt": 0.0, "failures": 0, "in_flight": False}

    def _current_interval() -> float:
        if not push_state["failures"]:
            return float(interval)
        return min(interval * 2 ** push_state["failures"], PUSH_BACKOFF_MAX_INTERVAL)

    def _elapsed() -> float:
        if not push_state["last_attempt"]:
            return float("inf")
        return monotonic() - push_state["last_attempt"]

    def _state(entity_id: str | None):
        if not entity_id:
            return None
        s = hass.states.get(entity_id)
        if not s or s.state in ("unknown", "unavailable", None):
            return None
        return s

    def _read_float(entity_id: str | None) -> tuple[float, str] | None:
        s = _state(entity_id)
        if s is None:
            return None
        try:
            value = float(s.state)
        except (ValueError, TypeError):
            return None
        return value, (s.attributes.get("unit_of_measurement") or "").lower()

    def _read_power_w() -> int | None:
        read = _read_float(power)
        if read is None:
            return None
        value, unit = read
        if unit in ENERGY_UNITS:
            return None  # verkeerd gekozen sensor; de config-flow waarschuwt al
        if unit in ("kw", "kilowatt"):
            value *= 1000
        return int(round(value))

    def _read_energy_kwh(entity_id: str | None) -> float | None:
        read = _read_float(entity_id)
        if read is None:
            return None
        value, unit = read
        # Sessie-energie staat bij veel laders in Wh (Peblar), en die als kWh
        # doorsturen maakt van een avondje laden 7000 kWh.
        if unit in ("wh", "watt-hour", "watthour"):
            value /= 1000
        elif unit in ("mwh", "megawatt-hour"):
            value *= 1000
        if value < 0:
            return None
        return round(value, 3)

    async def _do_push(_now=None) -> None:
        state["charger_pending_unsub"] = None
        if push_state["in_flight"]:
            return

        payload: dict[str, Any] = {"timestamp": _now_iso()}
        power_w = _read_power_w()
        if power_w is not None:
            payload["power_w"] = power_w
        s = _state(status)
        if s is not None:
            payload["status"] = str(s.state)[:64]
        p = _state(plugged)
        if p is not None and p.state in ("on", "off"):
            payload["plugged_in"] = p.state == "on"
        for key, entity_id in (("session_kwh", session), ("lifetime_kwh", total)):
            value = _read_energy_kwh(entity_id)
            if value is not None:
                payload[key] = value
        current = _read_float(max_current)
        if current is not None and current[0] > 0:
            payload["max_current_a"] = round(current[0], 1)
            payload["phases"] = phases
        if len(payload) == 1:
            return  # geen enkele meetwaarde beschikbaar; niets doorzetten

        push_state["in_flight"] = True
        push_state["last_attempt"] = monotonic()
        try:
            await client.push_charger_readings([payload], charger_meta or None)
            if push_state["failures"]:
                _LOGGER.debug(
                    "SlimHuys laadpaal-push hersteld na %d fouten", push_state["failures"]
                )
                push_state["failures"] = 0
        except SlimHuysApiError as err:
            push_state["failures"] = min(push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES)
            _LOGGER.debug(
                "SlimHuys laadpaal-push faalde (poging %d, volgende over %.0fs): %s",
                push_state["failures"], _current_interval(), err,
            )
        except Exception as err:  # noqa: BLE001
            push_state["failures"] = min(push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES)
            _LOGGER.warning("Onverwachte fout in laadpaal-push: %s", err)
        finally:
            push_state["in_flight"] = False

    @callback
    def _on_state_change(_event) -> None:
        if push_state["in_flight"] or state.get("charger_pending_unsub") is not None:
            return
        window = _current_interval()
        elapsed = _elapsed()
        if elapsed >= window:
            hass.async_create_task(_do_push())
        else:
            state["charger_pending_unsub"] = async_call_later(
                hass, max(0.1, window - elapsed), _do_push
            )

    async def _tick(_now) -> None:
        """Hartslag — een lader zonder auto staat uren stil zonder state-change."""
        if push_state["in_flight"] or _elapsed() < _current_interval():
            return
        await _do_push()

    sensors_to_watch = [
        e for e in (power, status, plugged, session, total, max_current) if e
    ]
    state["charger_unsub"] = async_track_state_change_event(
        hass, sensors_to_watch, _on_state_change
    )
    state["charger_timer_unsub"] = async_track_time_interval(
        hass, _tick, timedelta(seconds=interval)
    )


def _sensor_info(hass: HomeAssistant, reg_entry) -> dict[str, Any]:
    """device_class/state_class/eenheid van een registry-entry, met de state als vangnet.

    Niet elke integratie zet alles in het register: `device_class` kan alleen
    `original_device_class` zijn, `state_class` staat in `capabilities`, en
    de eenheid soms alleen in de state-attributen.
    """
    st = hass.states.get(reg_entry.entity_id)
    attrs = st.attributes if st else {}
    return {
        "entity_id": reg_entry.entity_id,
        "device_class": reg_entry.device_class
        or reg_entry.original_device_class
        or attrs.get("device_class"),
        "state_class": (reg_entry.capabilities or {}).get("state_class")
        or attrs.get("state_class"),
        "unit": reg_entry.unit_of_measurement or attrs.get("unit_of_measurement"),
        "disabled": reg_entry.disabled_by is not None,
    }


def _resolve_appliances(hass: HomeAssistant, stored: list[str]) -> list[dict[str, Any]]:
    """Gekozen vermogenssensoren → apparaten met id, naam en energiesensor.

    `stored` bevat registry-UUID's (of entity_ids); via de UUID vinden we
    ook een hernoemde entity terug. Een sensor die niet meer bestaat valt
    eruit met één waarschuwing.
    """
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)

    resolved: list[tuple[str, Any]] = []
    for value in stored:
        entity_id = er.async_resolve_entity_id(ent_reg, value)
        if not entity_id:
            _LOGGER.warning(
                "Apparaten-push: een gekozen vermogenssensor bestaat niet meer "
                "(%s); overgeslagen. Kies 'm opnieuw onder SlimHuys → Opties.",
                value,
            )
            continue
        resolved.append((entity_id, ent_reg.async_get(entity_id)))

    per_device: dict[str, int] = {}
    for _eid, reg in resolved:
        if reg is not None and reg.device_id:
            per_device[reg.device_id] = per_device.get(reg.device_id, 0) + 1

    appliances: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entity_id, reg in resolved:
        ext_id = external_id_for(reg.id if reg else None, entity_id)
        if ext_id in seen:
            continue
        seen.add(ext_id)

        st = hass.states.get(entity_id)
        friendly = (st.attributes.get("friendly_name") if st else None) or (
            (reg.name or reg.original_name) if reg else None
        )
        device_name = None
        energy_entity = None
        if reg is not None and reg.device_id:
            device = dev_reg.async_get(reg.device_id)
            if device is not None:
                device_name = device.name_by_user or device.name
            on_device = [
                _sensor_info(hass, e)
                for e in er.async_entries_for_device(ent_reg, reg.device_id)
                if e.domain == "sensor"
            ]
            siblings = [
                c["entity_id"] for c in on_device
                if (c["device_class"] or "").lower() == "power"
            ]
            energy_entity = pick_energy_sensor(entity_id, on_device, siblings)

        appliances.append({
            "external_id": ext_id,
            "name": appliance_name(
                device_name, friendly, entity_id,
                shared_device=bool(reg and reg.device_id and per_device[reg.device_id] > 1),
            ),
            "power_entity": entity_id,
            "energy_entity": energy_entity,
        })
    return appliances


def _maybe_start_appliance_push(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apparaten → `POST /v1/me/appliances/readings`, gebufferd.

    Anders dan de laadpaal-push (één reading per request) bufferen we hier:
    een huis kan tientallen stekkers hebben, en per state-change een request
    zou de API voor niets belasten. Per apparaat hooguit één sample per 5 s,
    elke 60 s een hartslag-sample, en elke 15 s gaat de buffer in batches van
    ≤ 50 apparaten de deur uit. Backoff bij fouten zoals de andere pushes; op
    404 (server kent het endpoint nog niet) pauzeert de functie stil en
    probeert het elke 15 minuten opnieuw.
    """
    stored = entry.options.get(CONF_APPLIANCES, entry.data.get(CONF_APPLIANCES)) or []
    if not stored:
        return

    appliances = _resolve_appliances(hass, list(stored))
    # Geen eigen SlimHuys-sensoren als apparaat (zie `_source_getter`).
    own = _own_entity_ids(hass)
    skipped = [a["power_entity"] for a in appliances if a["power_entity"] in own]
    if skipped:
        _LOGGER.warning(
            "Apparaten-push: %s is een sensor van SlimHuys zelf en wordt overgeslagen.",
            ", ".join(skipped),
        )
        appliances = [a for a in appliances if a["power_entity"] not in own]
    if not appliances:
        return

    state = hass.data[DOMAIN][entry.entry_id]
    client: SlimHuysClient = state["client"]
    buffer = ApplianceBuffer()
    names = {a["external_id"]: a["name"] for a in appliances}
    by_entity: dict[str, list[dict[str, Any]]] = {}
    for app in appliances:
        for eid in (app["power_entity"], app["energy_entity"]):
            if eid:
                by_entity.setdefault(eid, []).append(app)

    push_state: dict[str, Any] = {
        "last_attempt": 0.0,
        "failures": 0,
        "in_flight": False,
        "paused_until": 0.0,
        "warned_skipped": False,
        "warned_invalid": False,
    }

    _LOGGER.info(
        "Apparaten-push actief voor %d apparaat/apparaten (%d met energieteller)",
        len(appliances), sum(1 for a in appliances if a["energy_entity"]),
    )

    def _read(app: dict[str, Any]) -> dict | None:
        p = hass.states.get(app["power_entity"])
        e = hass.states.get(app["energy_entity"]) if app["energy_entity"] else None
        return make_reading(
            _now_iso(),
            power_w(p.state, p.attributes.get("unit_of_measurement")) if p else None,
            energy_kwh(e.state, e.attributes.get("unit_of_measurement")) if e else None,
        )

    def _sample(app: dict[str, Any]) -> None:
        now = monotonic()
        if buffer.can_sample(app["external_id"], now):
            buffer.add(app["external_id"], now, _read(app))
        else:
            buffer.pending.add(app["external_id"])

    def _current_interval() -> float:
        if not push_state["failures"]:
            return float(APPLIANCE_FLUSH_INTERVAL)
        return min(
            APPLIANCE_FLUSH_INTERVAL * 2 ** push_state["failures"],
            PUSH_BACKOFF_MAX_INTERVAL,
        )

    async def _flush() -> None:
        now = monotonic()
        if push_state["in_flight"] or now < push_state["paused_until"]:
            return
        if push_state["last_attempt"] and now - push_state["last_attempt"] < _current_interval():
            return
        batches = buffer.take_batches(names)
        if not batches:
            return

        push_state["in_flight"] = True
        push_state["last_attempt"] = now
        try:
            for index, body in enumerate(batches):
                try:
                    resp = await client.push_appliance_readings(body)
                except SlimHuysApiError as err:
                    if err.status == 404:
                        # Server is nog niet bijgewerkt. Geen fout van de
                        # gebruiker en geen storing: stil wachten. De samples
                        # van deze poging vervallen; de buffer zelf blijft
                        # begrensd op 120 per apparaat.
                        if not push_state["paused_until"]:
                            _LOGGER.info(
                                "SlimHuys kent de apparaten-push nog niet (404); "
                                "nieuwe poging over %d minuten.",
                                int(PUSH_BLOCKED_RETRY_INTERVAL // 60),
                            )
                        push_state["paused_until"] = monotonic() + PUSH_BLOCKED_RETRY_INTERVAL
                        return
                    if err.status == 422:
                        # Deze batch keurt de server af; opnieuw sturen helpt
                        # niet. Weggooien, doorgaan met de volgende, en het
                        # tempo terugschroeven zoals bij een storing.
                        push_state["failures"] = min(
                            push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES
                        )
                        if not push_state["warned_invalid"]:
                            _LOGGER.warning(
                                "SlimHuys weigerde een batch apparaat-metingen (422): %s",
                                err,
                            )
                            push_state["warned_invalid"] = True
                        continue
                    buffer.restore(batches[index:])
                    push_state["failures"] = min(
                        push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES
                    )
                    _LOGGER.debug(
                        "SlimHuys apparaten-push faalde (poging %d, volgende over %.0fs): %s",
                        push_state["failures"], _current_interval(), err,
                    )
                    return

                if push_state["paused_until"]:
                    _LOGGER.info("SlimHuys accepteert de apparaten-push nu.")
                    push_state["paused_until"] = 0.0
                if push_state["failures"]:
                    _LOGGER.debug(
                        "SlimHuys apparaten-push hersteld na %d fouten",
                        push_state["failures"],
                    )
                    push_state["failures"] = 0
                skipped = resp.get("skipped_new") if isinstance(resp, dict) else None
                if skipped and not push_state["warned_skipped"]:
                    _LOGGER.warning(
                        "SlimHuys heeft %s nieuw(e) apparaat/apparaten niet aangemaakt: "
                        "dit huis zit aan het maximum aantal apparaten. Haal apparaten "
                        "weg op slimhuys.nl of uit de SlimHuys-opties.",
                        skipped,
                    )
                    push_state["warned_skipped"] = True
        except Exception as err:  # noqa: BLE001
            push_state["failures"] = min(push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES)
            _LOGGER.warning("Onverwachte fout in apparaten-push: %s", err)
        finally:
            push_state["in_flight"] = False

    @callback
    def _on_state_change(event) -> None:
        for app in by_entity.get(event.data.get("entity_id"), ()):
            _sample(app)

    async def _tick(_now=None) -> None:
        """Achterstallige en hartslag-samples nemen, daarna de buffer flushen."""
        now = monotonic()
        for app in appliances:
            ext_id = app["external_id"]
            if (ext_id in buffer.pending and buffer.can_sample(ext_id, now)) or (
                buffer.heartbeat_due(ext_id, now)
            ):
                buffer.add(ext_id, now, _read(app))
        await _flush()

    # Eerste sample meteen, zodat SlimHuys de apparaten binnen ~15 s ziet.
    for app in appliances:
        _sample(app)

    state["appliance_unsub"] = async_track_state_change_event(
        hass, list(by_entity), _on_state_change
    )
    state["appliance_timer_unsub"] = async_track_time_interval(
        hass, _tick, timedelta(seconds=APPLIANCE_FLUSH_INTERVAL)
    )


# Payload-veld → config-sleutel van de entity waar het uit komt.
HEATPUMP_FIELDS = (
    ("power_w", CONF_HEATPUMP_POWER),
    ("heat_power_w", CONF_HEATPUMP_HEAT_POWER),
    ("electric_kwh_total", CONF_HEATPUMP_ELECTRIC_TOTAL),
    ("heat_kwh_total", CONF_HEATPUMP_HEAT_TOTAL),
    ("mode", CONF_HEATPUMP_MODE),
    ("outdoor_temp_c", CONF_HEATPUMP_OUTDOOR_TEMP),
    ("flow_temp_c", CONF_HEATPUMP_FLOW_TEMP),
    ("return_temp_c", CONF_HEATPUMP_RETURN_TEMP),
    ("dhw_temp_c", CONF_HEATPUMP_DHW_TEMP),
    ("room_temp_c", CONF_HEATPUMP_ROOM_TEMP),
    ("room_setpoint_c", CONF_HEATPUMP_ROOM_SETPOINT),
    ("boiler_active", CONF_HEATPUMP_BOILER),
)


def _heatpump_meta(entry: ConfigEntry) -> dict[str, Any]:
    """Metadata-envelope voor /readings én /daily: zelfde warmtepomp, zelfde id."""
    def _get(key, default=None):
        return entry.options.get(key, entry.data.get(key, default))

    return hp.build_meta(
        entry.entry_id,
        external_id=_get(CONF_HEATPUMP_EXTERNAL_ID),
        name=_get(CONF_HEATPUMP_NAME),
        brand=_get(CONF_HEATPUMP_BRAND),
        model=_get(CONF_HEATPUMP_MODEL),
        kind=_get(CONF_HEATPUMP_KIND) or hp.KIND_FULL,
        rated_power_kw=_get(CONF_HEATPUMP_RATED_POWER),
    )


def _maybe_start_heatpump_push(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Warmtepomp → `POST /v1/me/heatpump/readings`, elke 30 s een batch.

    Anders dan de batterij geen push per state-change: elke 30 s één sample in
    een buffer, en die buffer gaat in één request de deur uit zodra het
    interval (of de backoff) dat toelaat. Bij een storing blijven de samples
    bewaard (hooguit twee uur) en komen ze met de volgende geslaagde push mee.

    401/403 en 422 `ambiguous-heat-pump` zijn geen storing maar iets wat de
    gebruiker moet oplossen: dan een melding onder Reparaties en nog maar één
    poging per 15 minuten, net als `ambiguous-battery`. Zodra een push weer
    slaagt verdwijnt de melding vanzelf.
    """
    _get = _source_getter(hass, entry, "warmtepomp")

    if not _get(CONF_HEATPUMP_ENABLED, False):
        return
    if not _get(CONF_HEATPUMP_POWER):
        # Bewust geen waarschuwing: zonder vermogenssensor (alleen myVAILLANT)
        # gaan alleen de dagcijfers mee, via `_maybe_start_heatpump_daily_push`.
        # Het optieformulier laat "aan zonder vermogen én zonder dagcijfers"
        # niet toe.
        _LOGGER.debug(
            "Warmtepomp zonder vermogenssensor: geen metingen per kwartier, alleen dagcijfers"
        )
        return

    kind = _get(CONF_HEATPUMP_KIND) or hp.KIND_FULL
    sources = [
        (field, eid) for field, key in HEATPUMP_FIELDS
        if (eid := _get(key)) and not (field == "boiler_active" and kind != hp.KIND_HYBRID)
    ]
    meta = _heatpump_meta(entry)

    state = hass.data[DOMAIN][entry.entry_id]
    client: SlimHuysClient = state["client"]
    buffer = hp.ReadingBuffer()
    issue_ids = {
        "ambiguous": f"ambiguous_heat_pump_{entry.entry_id}",
        "auth": f"heat_pump_auth_{entry.entry_id}",
    }
    push_state: dict[str, Any] = {
        "last_attempt": 0.0,
        "failures": 0,
        "in_flight": False,
        "blocked": None,  # "ambiguous" | "auth" | "missing" | None
        "warned_rejected": False,
    }

    _LOGGER.info(
        "Warmtepomp-push actief (%s, %d entiteit(en))", meta["kind"], len(sources)
    )

    def _current_interval() -> float:
        if push_state["blocked"]:
            return PUSH_BLOCKED_RETRY_INTERVAL
        if not push_state["failures"]:
            return float(HEATPUMP_INTERVAL)
        return min(
            HEATPUMP_INTERVAL * 2 ** push_state["failures"], PUSH_BACKOFF_MAX_INTERVAL
        )

    def _sample() -> dict[str, Any] | None:
        temp_unit = hass.config.units.temperature_unit
        values: dict[str, Any] = {}
        for field, eid in sources:
            s = hass.states.get(eid)
            if s is None:
                continue
            values[field] = hp.read_value(field, eid, s.state, dict(s.attributes), temp_unit)
        return hp.build_reading(_now_iso(), values, kind)

    def _unblock() -> None:
        blocked = push_state["blocked"]
        if not blocked:
            return
        if blocked in issue_ids:
            ir.async_delete_issue(hass, DOMAIN, issue_ids[blocked])
        _LOGGER.info("SlimHuys accepteert de warmtepomp-push weer.")
        push_state["blocked"] = None

    def _block(reason: str, err: SlimHuysApiError) -> None:
        first = push_state["blocked"] != reason
        push_state["blocked"] = reason
        if reason == "missing":
            if first:
                _LOGGER.info(
                    "SlimHuys kent de warmtepomp-push nog niet (404); nieuwe poging over %d minuten.",
                    int(PUSH_BLOCKED_RETRY_INTERVAL // 60),
                )
            return
        if first:
            _LOGGER.error(
                "SlimHuys weigert de warmtepomp-push (%s). Zie Instellingen → Reparaties; "
                "er volgt elke %d minuten een nieuwe poging.",
                "meerdere warmtepompen, vul het serienummer in"
                if reason == "ambiguous" else "API-sleutel ongeldig of zonder schrijfrecht",
                int(PUSH_BLOCKED_RETRY_INTERVAL // 60),
            )
        else:
            _LOGGER.debug("Warmtepomp-push nog steeds geblokkeerd: %s", err)
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_ids[reason],
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING if reason == "ambiguous" else ir.IssueSeverity.ERROR,
            translation_key="ambiguous_heat_pump" if reason == "ambiguous" else "heat_pump_auth",
            learn_more_url="https://slimhuys.nl/app/warmtepomp",
        )

    async def _flush() -> None:
        if push_state["in_flight"] or not len(buffer):
            return
        if push_state["last_attempt"] and (
            monotonic() - push_state["last_attempt"] < _current_interval()
        ):
            return
        batch = buffer.take()
        push_state["in_flight"] = True
        push_state["last_attempt"] = monotonic()
        try:
            await client.push_heatpump_readings(batch, meta)
            _unblock()
            if push_state["failures"]:
                _LOGGER.debug(
                    "SlimHuys warmtepomp-push hersteld na %d fouten", push_state["failures"]
                )
                push_state["failures"] = 0
        except SlimHuysApiError as err:
            outcome = hp.classify_error(err.status, str(err))
            if outcome == "rejected":
                # De server keurt deze batch af; opnieuw sturen helpt niet.
                # Weggooien en het tempo terugschroeven zoals bij een storing.
                push_state["failures"] = min(
                    push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES
                )
                if not push_state["warned_rejected"]:
                    _LOGGER.warning(
                        "SlimHuys weigerde een batch warmtepomp-metingen (422): %s", err
                    )
                    push_state["warned_rejected"] = True
                return
            buffer.restore(batch)
            if outcome in ("auth", "ambiguous", "missing"):
                _block(outcome, err)
                return
            push_state["failures"] = min(
                push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES
            )
            _LOGGER.debug(
                "SlimHuys warmtepomp-push faalde (poging %d, volgende over %.0fs): %s",
                push_state["failures"], _current_interval(), err,
            )
        except Exception as err:  # noqa: BLE001
            buffer.restore(batch)
            push_state["failures"] = min(push_state["failures"] + 1, PUSH_BACKOFF_MAX_FAILURES)
            _LOGGER.warning("Onverwachte fout in warmtepomp-push: %s", err)
        finally:
            push_state["in_flight"] = False

    async def _tick(_now=None) -> None:
        """Sample nemen, daarna flushen als het interval dat toelaat.

        Ook zonder state-change: een warmtepomp die uren stilstaat op 0 W is
        informatie, en zonder hartslag ziet SlimHuys 'm als verdwenen.
        """
        buffer.add(_sample())
        await _flush()

    state["heatpump_timer_unsub"] = async_track_time_interval(
        hass, _tick, timedelta(seconds=HEATPUMP_INTERVAL)
    )


def _maybe_start_heatpump_daily_push(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Dagcijfers van myVAILLANT (myPyllant) → `POST /v1/me/heatpump/daily`.

    De sensoren tonen het lopende totaal van vandaag (reset om middernacht).
    `hp.DailyTracker` onthoudt per sensor vandaag en gisteren, zodat gisteren
    na middernacht nog één keer compleet meegaat. Gepusht wordt:
    - na een state-change van een gekozen sensor, hooguit eens per 5 minuten
      (wat binnen die 5 minuten binnenkomt pakt de minuut-tick op);
    - elk uur alles wat we weten, als vangnet;
    - na middernacht gisteren nog één keer.
    De server houdt per veld het maximum aan, dus herhalen is veilig.

    Foutafhandeling als de warmtepomp-push, met dezelfde Reparaties-meldingen
    (zelfde sleutel, zelfde warmtepomp, dus ook dezelfde oorzaak).
    """
    _get = _source_getter(hass, entry, "warmtepomp-dagcijfers")

    if not _get(CONF_HEATPUMP_ENABLED, False):
        return

    ent_reg = er.async_get(hass)
    sources: list[tuple[str, str]] = []
    for field, key in HEATPUMP_DAILY_FIELDS:
        for ref in _get(key) or []:
            entity_id = er.async_resolve_entity_id(ent_reg, ref)
            if entity_id in _get.own:
                _get.warn(entity_id)
                continue
            if not entity_id:
                _LOGGER.warning(
                    "Warmtepomp-dagcijfers: een gekozen sensor bestaat niet meer (%s); "
                    "overgeslagen. Kies 'm opnieuw onder SlimHuys → Opties.",
                    ref,
                )
                continue
            if (field, entity_id) not in sources:
                sources.append((field, entity_id))
    if not sources:
        return

    meta = _heatpump_meta(entry)
    state = hass.data[DOMAIN][entry.entry_id]
    client: SlimHuysClient = state["client"]
    tracker = hp.DailyTracker()
    by_entity: dict[str, list[str]] = {}
    for field, entity_id in sources:
        by_entity.setdefault(entity_id, []).append(field)
    issue_ids = {
        "ambiguous": f"ambiguous_heat_pump_{entry.entry_id}",
        "auth": f"heat_pump_auth_{entry.entry_id}",
    }
    push_state: dict[str, Any] = {
        "last_attempt": 0.0,
        "in_flight": False,
        "blocked": None,  # "ambiguous" | "auth" | "missing" | None
        "warned_rejected": False,
    }

    _LOGGER.info("Warmtepomp-dagcijfers (myVAILLANT) actief, %d sensor(en)", len(sources))

    def _today():
        return datetime.now(hp.NL_TZ).date()

    def _observe(entity_ids) -> None:
        today = _today()
        tracker.roll(today)
        for entity_id in entity_ids:
            s = hass.states.get(entity_id)
            if s is None:
                continue
            reading = hp.read_daily(
                s.state,
                s.attributes.get("unit_of_measurement"),
                s.attributes.get("last_reset"),
                s.last_updated,
            )
            if reading is None:
                continue
            for field in by_entity.get(entity_id, ()):
                tracker.observe(field, entity_id, reading[0], reading[1], today)

    def _current_interval() -> float:
        if push_state["blocked"]:
            return PUSH_BLOCKED_RETRY_INTERVAL
        return float(HEATPUMP_DAILY_MIN_INTERVAL)

    def _unblock() -> None:
        blocked = push_state["blocked"]
        if not blocked:
            return
        if blocked in issue_ids:
            ir.async_delete_issue(hass, DOMAIN, issue_ids[blocked])
        _LOGGER.info("SlimHuys accepteert de warmtepomp-dagcijfers weer.")
        push_state["blocked"] = None

    def _block(reason: str, err: SlimHuysApiError) -> None:
        first = push_state["blocked"] != reason
        push_state["blocked"] = reason
        if reason == "missing":
            if first:
                _LOGGER.info(
                    "SlimHuys kent de dagcijfers-push nog niet (404); nieuwe poging over %d minuten.",
                    int(PUSH_BLOCKED_RETRY_INTERVAL // 60),
                )
            return
        if first:
            _LOGGER.error(
                "SlimHuys weigert de warmtepomp-dagcijfers (%s). Zie Instellingen → Reparaties; "
                "er volgt elke %d minuten een nieuwe poging.",
                "meerdere warmtepompen, vul het serienummer in"
                if reason == "ambiguous" else "API-sleutel ongeldig of zonder schrijfrecht",
                int(PUSH_BLOCKED_RETRY_INTERVAL // 60),
            )
        else:
            _LOGGER.debug("Warmtepomp-dagcijfers nog steeds geblokkeerd: %s", err)
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_ids[reason],
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING if reason == "ambiguous" else ir.IssueSeverity.ERROR,
            translation_key="ambiguous_heat_pump" if reason == "ambiguous" else "heat_pump_auth",
            learn_more_url="https://slimhuys.nl/app/warmtepomp",
        )

    async def _flush() -> None:
        if push_state["in_flight"] or not tracker.has_dirty:
            return
        if push_state["last_attempt"] and (
            monotonic() - push_state["last_attempt"] < _current_interval()
        ):
            return
        today = _today()
        dates = tracker.take_dirty()
        days = tracker.build(dates, today)
        if not days:
            return  # alles buiten de grenzen of leeg: niets te sturen
        push_state["in_flight"] = True
        push_state["last_attempt"] = monotonic()
        try:
            await client.push_heatpump_daily(days, meta, hp.DAILY_SOURCE_MYVAILLANT)
            _unblock()
        except SlimHuysApiError as err:
            outcome = hp.classify_error(err.status, str(err))
            if outcome == "rejected":
                # Opnieuw sturen helpt niet; deze dagen gaan pas weer mee
                # als er een nieuwe waarde (of het uur-vangnet) komt.
                if not push_state["warned_rejected"]:
                    _LOGGER.warning(
                        "SlimHuys weigerde warmtepomp-dagcijfers (422): %s", err
                    )
                    push_state["warned_rejected"] = True
                return
            tracker.mark_dirty(dates)
            if outcome in ("auth", "ambiguous", "missing"):
                _block(outcome, err)
                return
            _LOGGER.debug("Warmtepomp-dagcijfers faalden, nieuwe poging over 5 minuten: %s", err)
        except Exception as err:  # noqa: BLE001
            tracker.mark_dirty(dates)
            _LOGGER.warning("Onverwachte fout in warmtepomp-dagcijfers: %s", err)
        finally:
            push_state["in_flight"] = False

    @callback
    def _on_state_change(event) -> None:
        entity_id = event.data.get("entity_id")
        if entity_id not in by_entity:
            return
        _observe([entity_id])
        hass.async_create_task(_flush())

    async def _tick(_now=None) -> None:
        """Elke minuut: dagwissel verwerken en wat klaarstaat versturen."""
        tracker.roll(_today())
        await _flush()

    async def _safety(_now=None) -> None:
        """Elk uur: alles opnieuw lezen en alles wat we weten nog eens sturen."""
        _observe(list(by_entity))
        tracker.mark_all_dirty(_today())
        await _flush()

    # Meteen een eerste keer, zodat SlimHuys de cijfers niet pas na een uur ziet.
    _observe(list(by_entity))
    hass.async_create_task(_flush())

    state["heatpump_daily_unsub"] = async_track_state_change_event(
        hass, list(by_entity), _on_state_change
    )
    state["heatpump_daily_timer_unsub"] = async_track_time_interval(
        hass, _tick, timedelta(seconds=HEATPUMP_DAILY_TICK)
    )
    state["heatpump_daily_safety_unsub"] = async_track_time_interval(
        hass, _safety, timedelta(seconds=HEATPUMP_DAILY_SAFETY_INTERVAL)
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
