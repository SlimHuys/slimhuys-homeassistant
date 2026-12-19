"""Foutafhandeling van de P1-push, los van Home Assistant (testbaar).

Tot v1.21.0 ging een geweigerde P1-push alleen naar het debuglog, en een
onleesbare verplichte sensor liet de push zonder enig spoor overslaan. Een
gebruiker zag dan "er komt niets binnen" zonder aanwijzing waarom. Deze module
bepaalt wat een fout betekent en welke tekst de Reparaties-melding krijgt; het
aanmaken en intrekken van de melding gebeurt in `__init__.py`.
"""

from __future__ import annotations

import json
import re

# Namen van de Reparaties-meldingen: id-prefix én vertaalsleutel in
# strings.json. Als constante, zodat de vertaaltest en __init__.py dezelfde
# bron gebruiken.
ISSUE_REFUSED = "p1_push_refused"
ISSUE_SENSORS_UNAVAILABLE = "p1_sensors_unavailable"

# Zo lang moet een verplichte sensor onleesbaar blijven voordat er een
# melding komt. Een herstart of een korte wifi-hik van de meter is geen
# probleem; tien minuten niets wel.
SENSORS_UNAVAILABLE_GRACE = 600.0

# Lengte van de servertekst in de melding. De API geeft een korte `detail`;
# alles daarboven is ruis (of een HTML-foutpagina van een proxy).
MAX_REASON_LEN = 240

_DETAIL_RE = re.compile(r'"(detail|title|message)"\s*:\s*"((?:[^"\\]|\\.)*)"')
_TAG_RE = re.compile(r"<[^>]+>")
_UNSAFE = str.maketrans({"{": "(", "}": ")", "[": "(", "]": ")", "<": " ", ">": " ", "`": "'"})


def classify_error(status: int | None, message: str) -> str:
    """Wat te doen met een mislukte P1-push.

    - `auth`: 401/403, of 422 `unpinned-key`. De sleutel is ongeldig, hoort
      bij geen huis, mag niet schrijven of is een token van een gekoppelde
      app. Opnieuw proberen op push-tempo helpt niet: melding plus het
      trage blocked-interval.
    - `rejected`: andere 4xx (validatie). Melding, maar gewone backoff: de
      volgende meting kan wel goed zijn.
    - `transient`: 5xx, 404, 408, 429, timeout en transportfouten. Geen
      melding, alleen backoff, zoals voorheen.
    """
    if status in (401, 403):
        return "auth"
    if status == 422 and "unpinned-key" in (message or ""):
        return "auth"
    if status is not None and 400 <= status < 500 and status not in (404, 408, 429):
        return "rejected"
    return "transient"


def server_reason(message: str) -> str:
    """Leesbare reden uit de foutmelding van de client.

    De client maakt er `HTTP 422: <body>` of `403: <body>` van, met de body
    afgekapt op 200 tekens; JSON parsen kan dus mislukken. Daarom eerst
    proberen te parsen, dan een regex op `detail`/`title`/`message`, en
    anders de kale tekst zonder HTML.
    """
    text = (message or "").strip()
    body = text.split(":", 1)[1].strip() if ":" in text else text

    reason = ""
    try:
        data = json.loads(body)
        if isinstance(data, dict):
            reason = str(data.get("detail") or data.get("title") or data.get("message") or "")
    except (ValueError, TypeError):
        pass
    if not reason:
        found = {k: v for k, v in _DETAIL_RE.findall(body)}
        raw = found.get("detail") or found.get("title") or found.get("message")
        if raw:
            try:
                reason = json.loads(f'"{raw}"')
            except ValueError:
                reason = raw
    if not reason:
        reason = _TAG_RE.sub(" ", body)
    return sanitize(reason) or "geen reden opgegeven"


def sanitize(text: str) -> str:
    """Eén regel, veilig om in een Reparaties-melding te zetten, begrensd.

    Accolades leest HA als placeholder. De melding wordt als markdown
    getoond, dus ook geen `[`, `]`, `<`, `>` of backticks: een servertekst
    (of de foutpagina van een proxy ertussen) mag geen link of opmaak
    in de melding zetten.
    """
    flat = str(text).translate(_UNSAFE)
    flat = " ".join(flat.split())
    if len(flat) > MAX_REASON_LEN:
        flat = flat[: MAX_REASON_LEN - 1].rstrip() + "…"
    return flat


def unreadable_sensors(states: dict[str, str | None]) -> list[str]:
    """Entity-id's van verplichte sensoren zonder bruikbare waarde.

    `states` is entity_id → state-string, of None als de entiteit niet
    bestaat (hernoemd of verwijderd). Volgorde blijft die van de invoer.
    """
    out = []
    for entity_id, state in states.items():
        if state in (None, "", "unknown", "unavailable"):
            out.append(entity_id)
            continue
        try:
            float(state)
        except (ValueError, TypeError):
            out.append(entity_id)
    return out


class UnavailableTracker:
    """Houdt bij sinds wanneer verplichte sensoren onleesbaar zijn.

    `update()` geeft True zodra de melding moet bestaan: er is iets onleesbaar
    én dat duurt al minstens `grace` seconden. Wordt alles weer leesbaar, dan
    begint de klok opnieuw.
    """

    def __init__(self, grace: float = SENSORS_UNAVAILABLE_GRACE) -> None:
        self.grace = grace
        self.since: float | None = None

    def update(self, unreadable: list[str], now: float) -> bool:
        if not unreadable:
            self.since = None
            return False
        if self.since is None:
            self.since = now
        return now - self.since >= self.grace


def drop_own_entities(
    configured: dict[str, str | None], own: set[str]
) -> tuple[dict[str, str | None], list[str]]:
    """Haal sensoren van SlimHuys zelf uit de P1-configuratie.

    Een eigen sensor (bijv. `sensor.slimhuys_…_teruggeleverd_vandaag`) als
    bron kiezen is een kringloop: die sensor krijgt pas een waarde als de
    push slaagt, en de push wacht op die waarde. Tot v1.22.0 kon dat gebeuren
    doordat de wizard bij een ontbrekende exportsensor blind de tweede
    kWh-sensor voorstelde. Zo'n keuze telt als "niet ingesteld".

    Geeft (opgeschoonde configuratie, weggehaalde entity-id's).
    """
    cleaned: dict[str, str | None] = {}
    dropped: list[str] = []
    for key, entity_id in configured.items():
        if entity_id and entity_id in own:
            cleaned[key] = None
            dropped.append(entity_id)
        else:
            cleaned[key] = entity_id
    return cleaned, dropped
