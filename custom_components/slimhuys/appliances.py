"""Apparaten (losse stekkers met energiemeting) → `POST /v1/me/appliances/readings`.

Alles hier is puur: geen Home Assistant-imports, zodat de tests de module
via het pad kunnen laden (zelfde aanpak als `p1_sensors.py`). De koppeling met
HA (registry, states, timers) zit in `__init__._maybe_start_appliance_push`.

Contract met de server (per request):
    {"appliances": [                      # 1..50
        {"external_id": "…", "name": "…",  # id 1..64 [A-Za-z0-9._:-], naam ≤ 80
         "readings": [                     # 1..120, oplopend in tijd
            {"timestamp": "ISO-8601", "power_w": float|None,
             "energy_kwh_total": float|None}]}]}
Een reading zonder vermogen én zonder teller gaat niet mee.
"""
from __future__ import annotations

import hashlib
import re
from collections import deque
from typing import Any, Iterable

MAX_APPLIANCES_PER_REQUEST = 50
MAX_READINGS_PER_APPLIANCE = 120
MAX_NAME_LENGTH = 80
EXTERNAL_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

# Per apparaat hooguit één sample per zoveel seconden: een stekker die elke
# seconde een nieuw vermogen publiceert hoeft niet elke seconde naar SlimHuys.
MIN_SAMPLE_SPACING = 5.0
# Ook zonder state-change een sample, zodat de server een apparaat dat uren
# stil op 0 W staat (of een teller die niet beweegt) als levend blijft zien.
HEARTBEAT_SECONDS = 60.0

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
ENERGY_STATE_CLASSES = ("total", "total_increasing")


def _to_float(state: Any) -> float | None:
    if state is None or str(state).strip().lower() in UNAVAILABLE:
        return None
    try:
        value = float(state)
    except (TypeError, ValueError):
        return None
    if value != value or value in (float("inf"), float("-inf")):  # NaN/inf
        return None
    return value


def power_w(state: Any, unit: str | None) -> float | None:
    """Sensorwaarde → W. kW/MW omrekenen; een energie-eenheid is geen vermogen.

    Zonder eenheid nemen we W aan: dat is wat HA voor `device_class: power`
    als standaard hanteert.
    """
    value = _to_float(state)
    if value is None:
        return None
    unit = (unit or "w").strip().lower()
    factor = _POWER_FACTORS.get(unit)
    if factor is None:
        return None  # Wh/kWh of iets onbekends: verkeerd gekozen sensor
    return round(value * factor, 1)


def energy_kwh(state: Any, unit: str | None) -> float | None:
    """Tellerstand → kWh. Wh/MWh omrekenen, net als bij batterij en laadpaal.

    Een teller in Wh als kWh doorsturen maakt van een waterkoker een
    smelterij; vandaar geen stille aanname zonder eenheid.
    """
    value = _to_float(state)
    if value is None or value < 0:
        return None
    factor = _ENERGY_FACTORS.get((unit or "").strip().lower())
    if factor is None:
        return None
    return round(value * factor, 3)


def external_id_for(registry_id: str | None, entity_id: str) -> str:
    """Stabiel id per apparaat: de entity-registry-UUID van de vermogenssensor.

    Die UUID blijft gelijk als je de entity hernoemt, dus SlimHuys ziet geen
    nieuw apparaat. Een sensor zonder registry-entry (geen unique_id) heeft
    geen UUID; dan een hash van de entity_id — `_` mag niet in het id.
    """
    if registry_id and EXTERNAL_ID_RE.match(registry_id):
        return registry_id
    digest = hashlib.sha256(entity_id.encode("utf-8")).hexdigest()[:40]
    return f"entity:{digest}"


def appliance_name(
    device_name: str | None,
    friendly_name: str | None,
    entity_id: str,
    *,
    shared_device: bool = False,
) -> str:
    """Naam = apparaatnaam (name_by_user ?? name), anders de friendly name.

    Delen meerdere gekozen vermogenssensoren één apparaat (stekkerdoos met
    losse uitgangen), dan is de apparaatnaam niet onderscheidend en nemen we
    de friendly name van de sensor.
    """
    candidates = (friendly_name, device_name) if shared_device else (device_name, friendly_name)
    for name in (*candidates, entity_id):
        if name and str(name).strip():
            return str(name).strip()[:MAX_NAME_LENGTH]
    return entity_id[:MAX_NAME_LENGTH]


def _tokens(entity_id: str) -> list[str]:
    return entity_id.split(".", 1)[-1].lower().split("_")


def _shared_prefix(a: str, b: str) -> int:
    n = 0
    for x, y in zip(_tokens(a), _tokens(b)):
        if x != y:
            break
        n += 1
    return n


def is_energy_candidate(candidate: dict[str, Any]) -> bool:
    """device_class energy + state_class total(_increasing) + energie-eenheid."""
    if candidate.get("disabled"):
        return False
    if (candidate.get("device_class") or "").lower() != "energy":
        return False
    if (candidate.get("state_class") or "").lower() not in ENERGY_STATE_CLASSES:
        return False
    unit = candidate.get("unit")
    return unit is None or unit.strip().lower() in _ENERGY_FACTORS


def pick_energy_sensor(
    power_entity_id: str,
    candidates: Iterable[dict[str, Any]],
    sibling_power_entity_ids: Iterable[str] = (),
) -> str | None:
    """Kies de energiesensor op hetzelfde apparaat als de vermogenssensor.

    `candidates` zijn de entities van dat apparaat (dicts met `entity_id`,
    `device_class`, `state_class`, `unit`, `disabled`). Heeft het apparaat
    meer vermogenssensoren (stekkerdoos), dan telt een energiesensor alleen
    als z'n naam duidelijker bij déze vermogenssensor hoort dan bij een
    andere: liever alleen vermogen dan een teller van de hele doos aan één
    uitgang hangen.
    """
    siblings = [s for s in sibling_power_entity_ids if s != power_entity_id]
    best: tuple | None = None
    for cand in candidates:
        eid = cand.get("entity_id")
        if not eid or eid == power_entity_id or not is_energy_candidate(cand):
            continue
        score = _shared_prefix(power_entity_id, eid)
        if siblings and score <= max(_shared_prefix(s, eid) for s in siblings):
            continue
        increasing = (cand.get("state_class") or "").lower() == "total_increasing"
        # Hoogste score wint, dan total_increasing, dan alfabetisch (stabiel).
        key = (-score, not increasing, eid)
        if best is None or key < best:
            best = key
    return best[2] if best else None


def make_reading(timestamp: str, power: float | None, energy: float | None) -> dict | None:
    """Eén reading, of None als er niets te melden valt."""
    if power is None and energy is None:
        return None
    return {"timestamp": timestamp, "power_w": power, "energy_kwh_total": energy}


class ApplianceBuffer:
    """Samples per apparaat bufferen en in batches volgens het contract leveren.

    `now` is een monotone klok in seconden, van buiten aangereikt zodat de
    tests de tijd kunnen sturen.
    """

    def __init__(
        self,
        *,
        min_spacing: float = MIN_SAMPLE_SPACING,
        heartbeat: float = HEARTBEAT_SECONDS,
        max_readings: int = MAX_READINGS_PER_APPLIANCE,
    ) -> None:
        self._min_spacing = min_spacing
        self._heartbeat = heartbeat
        self._max = max_readings
        self._samples: dict[str, deque] = {}
        self._last: dict[str, float] = {}
        self.pending: set[str] = set()

    def can_sample(self, external_id: str, now: float) -> bool:
        last = self._last.get(external_id)
        return last is None or now - last >= self._min_spacing

    def heartbeat_due(self, external_id: str, now: float) -> bool:
        last = self._last.get(external_id)
        return last is None or now - last >= self._heartbeat

    def add(self, external_id: str, now: float, reading: dict | None) -> bool:
        """Sample opnemen als de 5s-regel het toelaat. → True als opgenomen.

        Te vroeg? Dan blijft het apparaat `pending` en neemt de volgende flush
        de dan actuele waarde alsnog mee. Een lege reading (alles
        unavailable) telt wel als sample-moment, zodat een dode stekker niet
        elke state-change opnieuw gelezen wordt, maar gaat niet de buffer in.
        """
        if not self.can_sample(external_id, now):
            self.pending.add(external_id)
            return False
        self._last[external_id] = now
        self.pending.discard(external_id)
        if reading is None:
            return False
        buf = self._samples.setdefault(external_id, deque(maxlen=self._max))
        buf.append(reading)
        return True

    def size(self) -> int:
        return sum(len(b) for b in self._samples.values())

    def take_batches(self, names: dict[str, str]) -> list[dict[str, Any]]:
        """Leeg de buffer in request-bodies van ≤ 50 apparaten × ≤ 120 readings."""
        appliances = []
        for ext_id, buf in self._samples.items():
            if not buf:
                continue
            appliances.append({
                "external_id": ext_id,
                "name": names.get(ext_id, ext_id)[:MAX_NAME_LENGTH],
                "readings": list(buf)[-self._max:],
            })
        self._samples = {}
        return [
            {"appliances": appliances[i:i + MAX_APPLIANCES_PER_REQUEST]}
            for i in range(0, len(appliances), MAX_APPLIANCES_PER_REQUEST)
        ]

    def restore(self, batches: Iterable[dict[str, Any]]) -> None:
        """Mislukte batches terugzetten vóór wat er intussen bij kwam.

        De volgorde blijft oplopend in tijd; bij overloop vallen de oudste
        samples af (maxlen), nooit de nieuwste.
        """
        for batch in batches:
            for app in batch.get("appliances", []):
                ext_id = app["external_id"]
                newer = self._samples.get(ext_id, ())
                merged = deque(app["readings"], maxlen=self._max)
                merged.extend(newer)
                self._samples[ext_id] = merged
