"""Constants for the SlimHuys integration."""
import json
from datetime import timedelta
from pathlib import Path

DOMAIN = "slimhuys"
DEFAULT_BASE_URL = "https://api.slimhuys.nl"


def _read_manifest_version() -> str:
    """Lees version uit manifest.json — voorkomt drift in User-Agent."""
    try:
        with (Path(__file__).parent / "manifest.json").open() as fh:
            return json.load(fh).get("version", "0.0.0")
    except Exception:  # noqa: BLE001
        return "0.0.0"


VERSION = _read_manifest_version()

# Prijzen worden op vaste klokminuten opgehaald: zie poll_schedule.py.

# Idem voor `/v1/me/usage/current` (dagtotalen + dagkosten). De API rekent
# het `today`-blok per kwartier af, dus vaker pollen levert geen nieuwe
# informatie op — alleen requests.
USAGE_SCAN_INTERVAL = timedelta(minutes=5)

# Alle prijs-timestamps worden in NL-tijd geïnterpreteerd — dag- en uurgrenzen
# op het dashboard moeten met de EPEX-dag meelopen, niet met de HA-systeem-tz.
TIMEZONE = "Europe/Amsterdam"

# De API geeft `resolution_minutes` per leverancier (15 of 60). Deze fallback
# geldt alleen als dat veld ontbreekt — nooit raden op basis van puntaantal.
DEFAULT_RESOLUTION_MINUTES = 60

# Lengte van het venster dat `sensor.*_goedkoopste_blok_*` zoekt.
CHEAPEST_BLOCK_HOURS = 3

# Config-flow keys
CONF_API_KEY = "api_key"
CONF_BASE_URL = "base_url"
CONF_SUPPLIER = "supplier"
CONF_P1_ENABLED = "p1_enabled"
CONF_P1_CONSUMPTION = "p1_consumption_sensor"
CONF_P1_DELIVERY = "p1_delivery_sensor"
CONF_P1_POWER = "p1_power_sensor"
# Tweede tariefregister voor meters zonder totaalstand (ESPHome-DSMR). De
# push telt hoofd- en tarief-2-sensor op tot één cumulatieve stand.
CONF_P1_CONSUMPTION_T2 = "p1_consumption_t2_sensor"
CONF_P1_DELIVERY_T2 = "p1_delivery_t2_sensor"
CONF_P1_INTERVAL = "p1_interval_seconds"

# Optionele 3-fase + gas — leeg laten als de meter ze niet exposeert.
CONF_P1_VOLTAGE_L1 = "p1_voltage_l1_sensor"
CONF_P1_VOLTAGE_L2 = "p1_voltage_l2_sensor"
CONF_P1_VOLTAGE_L3 = "p1_voltage_l3_sensor"
CONF_P1_CURRENT_L1 = "p1_current_l1_sensor"
CONF_P1_CURRENT_L2 = "p1_current_l2_sensor"
CONF_P1_CURRENT_L3 = "p1_current_l3_sensor"
CONF_P1_POWER_L1 = "p1_power_l1_sensor"
CONF_P1_POWER_L2 = "p1_power_l2_sensor"
CONF_P1_POWER_L3 = "p1_power_l3_sensor"
# DSMR publiceert per fase TWEE waarden (consumed + returned). Voor signed
# netto-vermogen per fase moet je beide koppelen.
CONF_P1_POWER_RETURNED_L1 = "p1_power_returned_l1_sensor"
CONF_P1_POWER_RETURNED_L2 = "p1_power_returned_l2_sensor"
CONF_P1_POWER_RETURNED_L3 = "p1_power_returned_l3_sensor"
# Totale teruglevering (OBIS 1-0:2.7.0), het tegenhanger-register van
# CONF_P1_POWER. Tot v1.7.0 ontbrak deze en ging active_power_returned_w
# hardcoded als 0 mee in elke push.
CONF_P1_POWER_RETURNED = "p1_power_returned_sensor"
CONF_P1_GAS = "p1_gas_sensor"

# P1-mode (v0.5.0+): drie wederzijds-exclusieve P1-bronnen per entry.
CONF_P1_MODE = "p1_mode"
P1_MODE_NONE = "none"
P1_MODE_PUSH = "push"  # HA → SlimHuys (DSMR-sensors → POST /me/readings)
P1_MODE_PULL = "pull"  # SlimHuys → HA (SSE /me/usage/live-events → entities)

# Pull-mode opties
CONF_PULL_POLL_FALLBACK = "pull_poll_fallback"
CONF_PULL_PROBE_AT_SETUP = "pull_probe_at_setup"
DEFAULT_PULL_POLL_FALLBACK = True
DEFAULT_PULL_PROBE_AT_SETUP = True

# SSE-tuning
SSE_RECONNECT_INITIAL_DELAY = 1.0
SSE_RECONNECT_MAX_DELAY = 30.0
SSE_HEARTBEAT_TIMEOUT = 45  # 3× server-ping-window van 15s — robuust tegen jitter
# Polling-fallback tijdens SSE-uitval: begint op 5s en verdubbelt zolang de
# stream down blijft, tot maximaal 60s. Een storing van uren mag niet
# eindeloos elke 5 seconden tegen de API blijven aankloppen.
POLL_FALLBACK_INITIAL_INTERVAL = 5.0
POLL_FALLBACK_MAX_INTERVAL = 60.0

# Sensor unique-id-suffixes voor pull-mode entities (stabiel over restarts)
LIVE_SUFFIX_ACTIVE_POWER = "live_active_power"
LIVE_SUFFIX_ACTIVE_POWER_RETURNED = "live_active_power_returned"
LIVE_SUFFIX_NET_POWER = "live_net_power"
LIVE_SUFFIX_CONSUMPTION_TOTAL = "live_consumption_total"
LIVE_SUFFIX_DELIVERY_TOTAL = "live_delivery_total"
LIVE_SUFFIX_VOLTAGE_L1 = "live_voltage_l1"
LIVE_SUFFIX_VOLTAGE_L2 = "live_voltage_l2"
LIVE_SUFFIX_VOLTAGE_L3 = "live_voltage_l3"
LIVE_SUFFIX_CURRENT_L1 = "live_current_l1"
LIVE_SUFFIX_CURRENT_L2 = "live_current_l2"
LIVE_SUFFIX_CURRENT_L3 = "live_current_l3"
LIVE_SUFFIX_POWER_L1 = "live_power_l1"
LIVE_SUFFIX_POWER_L2 = "live_power_l2"
LIVE_SUFFIX_POWER_L3 = "live_power_l3"
LIVE_SUFFIX_GAS_TOTAL = "live_gas_total"
LIVE_SUFFIX_WATER_TOTAL = "live_water_total"
LIVE_SUFFIX_TEMPERATURE = "live_temperature"
LIVE_SUFFIX_HUMIDITY = "live_humidity"
LIVE_SUFFIX_WATER_FLOW = "live_water_flow"
LIVE_SUFFIX_POWER_FAILURES = "live_power_failures"
LIVE_SUFFIX_LONG_POWER_FAILURES = "live_long_power_failures"
LIVE_SUFFIX_VOLTAGE_SAGS_L1 = "live_voltage_sags_l1"
LIVE_SUFFIX_VOLTAGE_SAGS_L2 = "live_voltage_sags_l2"
LIVE_SUFFIX_VOLTAGE_SAGS_L3 = "live_voltage_sags_l3"
LIVE_SUFFIX_VOLTAGE_SWELLS_L1 = "live_voltage_swells_l1"
LIVE_SUFFIX_VOLTAGE_SWELLS_L2 = "live_voltage_swells_l2"
LIVE_SUFFIX_VOLTAGE_SWELLS_L3 = "live_voltage_swells_l3"

# Sensor unique-id-suffixes voor de dagtotalen uit `/me/usage/current`
USAGE_SUFFIX_COST_TODAY = "usage_cost_today"
USAGE_SUFFIX_REVENUE_TODAY = "usage_revenue_today"
USAGE_SUFFIX_GAS_COST_TODAY = "usage_gas_cost_today"
USAGE_SUFFIX_NET_COST_TODAY = "usage_net_cost_today"
USAGE_SUFFIX_CONSUMED_TODAY = "usage_consumed_today"
USAGE_SUFFIX_DELIVERED_TODAY = "usage_delivered_today"
USAGE_SUFFIX_PRODUCED_TODAY = "usage_produced_today"
USAGE_SUFFIX_OWN_CONSUMPTION_TODAY = "usage_own_consumption_today"
USAGE_SUFFIX_GAS_TODAY = "usage_gas_today"

# ----- Thuisbatterij (HA → SlimHuys, `POST /v1/me/battery/readings`) -----
# Staat los van CONF_P1_MODE: een huis kan zijn P1 pushen én een batterij
# hebben, of een batterij zonder P1-koppeling. Vandaar een eigen enable-vlag
# in plaats van een vierde P1-mode.
CONF_BATTERY_ENABLED = "battery_enabled"
CONF_BATTERY_SOC = "battery_soc_sensor"
CONF_BATTERY_POWER = "battery_power_sensor"
# Alternatief voor CONF_BATTERY_POWER: twee altijd-positieve sensoren. Wordt
# tot één signed waarde verrekend (laden − ontladen).
CONF_BATTERY_CHARGE_POWER = "battery_charge_power_sensor"
CONF_BATTERY_DISCHARGE_POWER = "battery_discharge_power_sensor"
# HA-integraties zijn het onderling niet eens over het teken van een
# batterij-vermogenssensor: sommige rapporteren ontladen positief. De API
# hanteert + = laden, dus bied een expliciete omkering aan in plaats van te
# gokken op merk of entity-naam.
CONF_BATTERY_INVERT_POWER = "battery_invert_power"
CONF_BATTERY_CHARGED_TOTAL = "battery_charged_total_sensor"
CONF_BATTERY_DISCHARGED_TOTAL = "battery_discharged_total_sensor"
CONF_BATTERY_MODE = "battery_mode_entity"
CONF_BATTERY_TEMP = "battery_temp_sensor"
CONF_BATTERY_PV_POWER = "battery_pv_power_sensor"
CONF_BATTERY_INTERVAL = "battery_interval_seconds"
# Metadata die met elke push meegaat; de API auto-provisiont hierop.
CONF_BATTERY_NAME = "battery_name"
CONF_BATTERY_BRAND = "battery_brand"
CONF_BATTERY_MODEL = "battery_model"
CONF_BATTERY_EXTERNAL_ID = "battery_external_id"
CONF_BATTERY_CAPACITY = "battery_capacity_kwh"

# Ondergrens 1s, gelijk aan MIN_P1_INTERVAL. In v1.9.x stond dit op 5 met het
# argument dat een omvormer toch trager publiceert — maar dat is een reden om
# er geen 1 te kíézen, geen reden om het te verbieden. Wie op batterij-
# vermogen schakelt heeft die resolutie nodig, en de throttle (niet de
# ondergrens) is wat de API beschermt. Duplicaten upsert de API weg op
# (battery_id, timestamp_utc).
DEFAULT_BATTERY_INTERVAL = 30
MIN_BATTERY_INTERVAL = 1
MAX_BATTERY_INTERVAL = 300

# Sensor unique-id-suffixes voor pull-mode batterij-entities. Per batterij
# gesuffixt met de battery-id, want een huis kan er meerdere hebben.
BATTERY_SUFFIX_SOC = "battery_soc"
BATTERY_SUFFIX_POWER = "battery_power"
BATTERY_SUFFIX_STATE = "battery_state"
BATTERY_SUFFIX_ENERGY = "battery_energy"
BATTERY_SUFFIX_TEMP = "battery_temp"

# ----- Zonnepanelen (HA → SlimHuys, `POST /v1/me/solar/readings`) -----
# Staat los van zowel CONF_P1_MODE als de batterij-vlag: een huis kan zijn
# P1 pushen én panelen hebben, of alleen panelen. SlimHuys haalt opwek
# anders alleen uit een cloud-koppeling met de omvormer (GoodWe, SolarEdge,
# Enphase) — heb je een ander merk, dan bleven `opwek_vandaag` en
# `eigen_verbruik_vandaag` leeg terwijl HA de omvormer allang uitleest.
CONF_SOLAR_ENABLED = "solar_enabled"
CONF_SOLAR_POWER = "solar_power_sensor"
# Levenslange kWh-teller. Optioneel maar sterk aanbevolen: de API rekent er
# de kwartier-opwek uit als delta, wat nauwkeuriger is dan integreren over
# het momentaan vermogen. Zonder teller valt de API terug op integratie.
CONF_SOLAR_TOTAL = "solar_total_sensor"
CONF_SOLAR_INTERVAL = "solar_interval_seconds"
# Metadata die met elke push meegaat; de API auto-provisiont hierop.
CONF_SOLAR_NAME = "solar_name"
CONF_SOLAR_EXTERNAL_ID = "solar_external_id"
# kWp — voedt de opbrengst-voorspelling op slimhuys.nl. Zonder capaciteit
# kan er geen forecast berekend worden; de opwek-registratie werkt wel.
CONF_SOLAR_CAPACITY = "solar_capacity_kwp"

# Zelfde ondergrens als P1 en batterij, om dezelfde reden: de throttle
# beschermt de API, niet het minimum. Een omvormer publiceert in de praktijk
# elke 5-30s, dus daar ligt het echte tempo.
DEFAULT_SOLAR_INTERVAL = 30
MIN_SOLAR_INTERVAL = 1
MAX_SOLAR_INTERVAL = 300

# Een vermogen dat de bron zo lang niet meer heeft geschreven, is bevroren:
# de omvormer-integratie is blijven hangen zonder op `unavailable` te gaan.
# Ruim boven het trage eind van cloud-integraties (SolarEdge en Enphase
# pollen per 15 min), zodat die niet onterecht wegvallen.
SOLAR_POWER_STALE_SECONDS = 1800

# ----- Laadpaal (HA → SlimHuys, `POST /v1/me/charger/readings`) -----
# Voor laders zonder publieke cloud-API (Peblar, Alfen, Wallbox, go-e): HA
# leest ze lokaal uit, SlimHuys kan dat niet. Alleen uitlezen; aansturen
# volgt later via hetzelfde acties-mechanisme als Easee/Zaptec.
CONF_CHARGER_ENABLED = "charger_enabled"
CONF_CHARGER_POWER = "charger_power_sensor"
# Vrije status-tekst (Peblar `cp_state`: no_ev_connected/suspended/charging).
# De vertaling naar laden/aangesloten/vrij doet de API, zodat een nieuw merk
# geen update van deze integratie vereist.
CONF_CHARGER_STATUS = "charger_status_entity"
# Alternatief/aanvulling op status: "auto aangesloten" als binary_sensor.
CONF_CHARGER_PLUGGED = "charger_plugged_entity"
CONF_CHARGER_SESSION = "charger_session_sensor"
CONF_CHARGER_TOTAL = "charger_total_sensor"
# Stroomlimiet in A (Peblar: `number.*_charge_limit`). SlimHuys rekent er het
# laadvermogen uit voor de laadduur van een slim laadmoment.
CONF_CHARGER_MAX_CURRENT = "charger_max_current_entity"
CONF_CHARGER_PHASES = "charger_phases"
CONF_CHARGER_INTERVAL = "charger_interval_seconds"
CONF_CHARGER_NAME = "charger_name"
CONF_CHARGER_BRAND = "charger_brand"
CONF_CHARGER_EXTERNAL_ID = "charger_external_id"

DEFAULT_CHARGER_INTERVAL = 30
MIN_CHARGER_INTERVAL = 1
MAX_CHARGER_INTERVAL = 300
DEFAULT_CHARGER_PHASES = 3

# ----- Apparaten (HA → SlimHuys, `POST /v1/me/appliances/readings`) -----
# Losse apparaten met energiemeting (Ikea Matter-stekkers, Shelly, …). De
# gebruiker kiest alleen vermogenssensoren; de energiesensor op hetzelfde
# apparaat zoekt de integratie zelf (zie `appliances.pick_energy_sensor`).
# Opgeslagen als entity-registry-UUID's (of entity_id voor een sensor zonder
# registry-entry), zodat hernoemen van een entity de koppeling niet breekt.
# Lege lijst = functie uit. Het koppelen aan een groep in de meterkast
# gebeurt op slimhuys.nl, niet hier.
CONF_APPLIANCES = "appliance_power_sensors"
# Hoe vaak de buffer naar SlimHuys gaat. Per apparaat hooguit één sample per
# 5 s en elke 60 s een hartslag-sample: zie `appliances.py`.
APPLIANCE_FLUSH_INTERVAL = 15

# ----- Warmtepomp (HA → SlimHuys, `POST /v1/me/heatpump/readings`) -----
# Volledig elektrisch én hybride. Alleen meten; sturen is bewust buiten
# scope (contract: slimhuys-app docs/WARMTEPOMP.md). Payloadlogica in
# `heatpump.py`, de koppeling met HA in `__init__._maybe_start_heatpump_push`.
CONF_HEATPUMP_ENABLED = "heatpump_enabled"
# Elektrisch opgenomen vermogen (W of kW): het enige verplichte veld.
CONF_HEATPUMP_POWER = "heatpump_power_sensor"
# Thermisch afgegeven vermogen. Zonder warmte (vermogen of teller) geen COP;
# dat is normaal, de Vaillant VR940 geeft geen warmte via EEBUS.
CONF_HEATPUMP_HEAT_POWER = "heatpump_heat_power_sensor"
CONF_HEATPUMP_ELECTRIC_TOTAL = "heatpump_electric_total_sensor"
CONF_HEATPUMP_HEAT_TOTAL = "heatpump_heat_total_sensor"
# Stand: sensor/select (vrije tekst), climate (hvac_action) of water_heater.
CONF_HEATPUMP_MODE = "heatpump_mode_entity"
CONF_HEATPUMP_OUTDOOR_TEMP = "heatpump_outdoor_temp_sensor"
CONF_HEATPUMP_FLOW_TEMP = "heatpump_flow_temp_sensor"
CONF_HEATPUMP_RETURN_TEMP = "heatpump_return_temp_sensor"
CONF_HEATPUMP_DHW_TEMP = "heatpump_dhw_temp_sensor"
CONF_HEATPUMP_ROOM_TEMP = "heatpump_room_temp_sensor"
CONF_HEATPUMP_ROOM_SETPOINT = "heatpump_room_setpoint_entity"
# Alleen bij een hybride: brandt de cv-ketel (binary_sensor).
CONF_HEATPUMP_BOILER = "heatpump_boiler_entity"
# Metadata die met elke push meegaat; de API auto-provisiont hierop.
CONF_HEATPUMP_KIND = "heatpump_kind"
CONF_HEATPUMP_NAME = "heatpump_name"
CONF_HEATPUMP_BRAND = "heatpump_brand"
CONF_HEATPUMP_MODEL = "heatpump_model"
CONF_HEATPUMP_RATED_POWER = "heatpump_rated_power_kw"
# Serienummer; leeg = stabiel id per config entry (`heatpump.default_external_id`).
CONF_HEATPUMP_EXTERNAL_ID = "heatpump_external_id"

# Elke 30 s een sample én een batch. Het contract vraagt 30–60 s; een
# warmtepomp verandert trager dan een batterij en de VR940 publiceert z'n
# vermogen zelf maar ongeveer eens per minuut.
HEATPUMP_INTERVAL = 30

# Dagcijfers van de fabrikant (myVAILLANT via myPyllant) →
# `POST /v1/me/heatpump/daily`. Per veld een lijst sensoren (registry-UUID's,
# zoals bij de apparaten), want buitenunit en hydraulisch station hebben elk
# een eigen sensor en die tellen we op. Lege lijst = veld niet gebruiken.
CONF_HEATPUMP_DAILY_ELECTRIC_HEATING = "heatpump_daily_electric_heating"
CONF_HEATPUMP_DAILY_ELECTRIC_DHW = "heatpump_daily_electric_dhw"
CONF_HEATPUMP_DAILY_ELECTRIC_COOLING = "heatpump_daily_electric_cooling"
CONF_HEATPUMP_DAILY_HEAT_HEATING = "heatpump_daily_heat_heating"
CONF_HEATPUMP_DAILY_HEAT_DHW = "heatpump_daily_heat_dhw"
CONF_HEATPUMP_DAILY_HEAT_COOLING = "heatpump_daily_heat_cooling"
# Payload-veld (`heatpump.DAILY_FIELDS`) → config-sleutel.
HEATPUMP_DAILY_FIELDS = (
    ("electric_heating_kwh", CONF_HEATPUMP_DAILY_ELECTRIC_HEATING),
    ("electric_dhw_kwh", CONF_HEATPUMP_DAILY_ELECTRIC_DHW),
    ("electric_cooling_kwh", CONF_HEATPUMP_DAILY_ELECTRIC_COOLING),
    ("heat_heating_kwh", CONF_HEATPUMP_DAILY_HEAT_HEATING),
    ("heat_dhw_kwh", CONF_HEATPUMP_DAILY_HEAT_DHW),
    ("heat_cooling_kwh", CONF_HEATPUMP_DAILY_HEAT_COOLING),
)
# Hooguit eens per 5 minuten een push (contract); de bron ververst toch maar
# eens per uur. Elke minuut kijken of er iets klaarstaat, elk uur als
# vangnet alles opnieuw.
HEATPUMP_DAILY_MIN_INTERVAL = 300
HEATPUMP_DAILY_TICK = 60
HEATPUMP_DAILY_SAFETY_INTERVAL = 3600

# Eenheden waaraan een energie-sensor te herkennen is. Een vermogens-veld met
# zo'n eenheid is een verkeerd gekozen sensor, geen vermogen.
ENERGY_UNITS = ("wh", "kwh", "mwh", "watt-hour", "watthour", "kilowatt-hour", "megawatt-hour")

# Service names
SERVICE_PUSH_READING = "push_reading"

# Drempel (kale EPEX, €/kWh) waaronder `binary_sensor.*_negatieve_prijs_nu` aan
# gaat. 0 = strikt negatief. Verlaag (bijv. -0.02) als je pas wilt curtailen
# wanneer de EPEX ver genoeg onder nul zit om de terugleverkosten te dekken.
NEGATIVE_PRICE_THRESHOLD = 0.0

# Idem voor `binary_sensor.*_negatieve_all_in_prijs_nu`, maar dan over de
# totaalprijs incl. energiebelasting, opslag en btw. Apart instelbaar: hier wil
# je meestal juist een positieve drempel (bijv. 0.05) als "spotgoedkoop" al
# genoeg is om te laden — niet pas onder nul.
NEGATIVE_ALL_IN_PRICE_THRESHOLD = 0.0

# Reasonable default supplier
DEFAULT_SUPPLIER = "frank-energie"

# Push every 30 seconds by default — voldoende real-time zonder
# de SlimHuys API of Postmark-rate-limits te raken.
DEFAULT_P1_INTERVAL = 30

# Ondergrens van het push-interval blijft bewust 1s: automations die op
# live vermogen schakelen hebben die resolutie nodig. Eén instance haalt dan
# 60 req/min tegen een limiet van 600/min per key — ruim binnen budget, en
# sinds v1.7.0 kan een falende API dat niet meer opblazen (zie de backoff
# hieronder). In v1.7.0 stond dit kort op 5; teruggedraaid in v1.7.1.
MIN_P1_INTERVAL = 1
MAX_P1_INTERVAL = 300

# Backoff bij opeenvolgende push-fouten, zelfde patroon als de SSE-fallback
# hierboven: verdubbel het interval per mislukte poging, tot maximaal 300s,
# en reset zodra er weer één slaagt. Zonder dit bleef elke state-change een
# directe push triggeren zolang de API faalde — precies wanneer die de
# minste extra requests kan hebben.
PUSH_BACKOFF_MAX_INTERVAL = 300.0
PUSH_BACKOFF_MAX_FAILURES = 8

# Aparte, veel ruimere wachttijd voor pushes die niet op een storing maar op
# een configuratieconflict stuiten: meerdere batterijen zonder serienummer om
# ze uit elkaar te houden, of opwek die al via de omvormer-cloud binnenkomt.
# Backoff-tempo is daar zinloos — de fix zit aan de SlimHuys-kant en duurt
# minuten tot dagen. Toch blijven proberen in plaats van definitief stoppen,
# want een gestopte push blijft anders dood tot iemand de integratie herlaadt,
# ook lang nadat het conflict is opgelost. 15 minuten kost 4 requests per uur.
PUSH_BLOCKED_RETRY_INTERVAL = 900.0
