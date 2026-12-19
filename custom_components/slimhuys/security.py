"""Kleine, pure veiligheidsregels (geen Home Assistant-imports, los testbaar).

- De basis-URL moet https zijn: de API-key gaat bij elke call als
  Bearer-header mee, en over http leest iedereen op het pad die mee.
- Eén SSE-frame mag niet onbegrensd groeien: een stream die eindeloos
  `data:`-regels zonder lege regel stuurt, zou het geheugen van HA vullen.
"""

from __future__ import annotations

from urllib.parse import urlsplit

# Ruim boven de grootste echte payload (een `current`-event is enkele kB).
MAX_SSE_FRAME_BYTES = 256 * 1024


def is_secure_base_url(url: str) -> bool:
    """True voor een https-URL met host en zonder inloggegevens in de URL."""
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return False
    if parts.scheme.lower() != "https" or not parts.hostname:
        return False
    # user:pass@host zou in logs en foutmeldingen belanden.
    return parts.username is None and parts.password is None


class SseFrameBuffer:
    """Verzamelt `data:`-regels van één frame, met een plafond in bytes."""

    def __init__(self, limit: int = MAX_SSE_FRAME_BYTES) -> None:
        self._limit = limit
        self._lines: list[str] = []
        self._size = 0
        self.overflowed = False

    def add(self, line: str) -> None:
        if self.overflowed:
            return
        self._size += len(line.encode("utf-8")) + 1
        if self._size > self._limit:
            # Rest van dit frame weggooien tot de volgende lege regel.
            self.overflowed = True
            self._lines = []
            return
        self._lines.append(line)

    def take(self) -> str | None:
        """Geef de frame-data en begin opnieuw; None bij leeg of te groot."""
        data = None if self.overflowed or not self._lines else "\n".join(self._lines)
        self._lines = []
        self._size = 0
        self.overflowed = False
        return data
