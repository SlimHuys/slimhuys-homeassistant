"""Wanneer de prijs-coordinator ophaalt: uitgelijnd op de klok.

Met een vrijlopend interval van 5 minuten viel een ophaalmoment willekeurig
binnen het kwartier. Na een kwartierwissel bleef `huidige_prijs` dan tot vijf
minuten op de prijs van het vórige kwartier staan, en het Energy-dashboard
rekende die minuten tegen de verkeerde prijs af. Door op :00, :05, :10, …
op te halen valt elke kwartier- en uurwissel samen met een ophaalmoment,
zonder één extra request.

Elke installatie krijgt een vaste offset van een paar seconden: anders vragen
alle installaties op precies dezelfde seconde de API om een prijs.

Geen Home Assistant-imports, zodat de tests dit los kunnen laden.
"""
from __future__ import annotations

import hashlib

# Minuten (UTC én NL: de offset is altijd een heel aantal uren) waarop we
# ophalen. Elke kwartiergrens (0, 15, 30, 45) zit erin.
POLL_MINUTES: tuple[int, ...] = tuple(range(0, 60, 5))

# Na de wissel wachten we minstens even, zodat de server-klok de nieuwe slot
# ook al als 'nu' ziet. Bovengrens ruim onder een minuut.
MIN_OFFSET_SECONDS = 2
MAX_OFFSET_SECONDS = 29


def poll_offset_seconds(key: str) -> int:
    """Vaste seconde binnen de minuut voor deze installatie.

    sha256 i.p.v. `hash()`: die laatste is per Python-proces anders, en dan
    verschuift de offset bij elke herstart van Home Assistant.
    """
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    span = MAX_OFFSET_SECONDS - MIN_OFFSET_SECONDS + 1
    return MIN_OFFSET_SECONDS + int.from_bytes(digest[:4], "big") % span
