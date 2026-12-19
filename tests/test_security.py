"""Tests voor de pure veiligheidsregels (https-basis-URL, SSE-framegrens).

Zelfde aanpak als test_p1_push: `security.py` importeert niets van Home
Assistant en wordt via het pad geladen. Daarnaast controleren we in de broncode
dat config-flow, SSE-client en service de regels ook echt gebruiken.
Draaien: `python3 -m pytest tests/`.
"""

import importlib.util
import json
from pathlib import Path

_DIR = Path(__file__).parent.parent / "custom_components" / "slimhuys"
_spec = importlib.util.spec_from_file_location("security", _DIR / "security.py")
sec = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sec)


def test_https_url_is_veilig():
    assert sec.is_secure_base_url("https://api.slimhuys.nl")
    assert sec.is_secure_base_url("HTTPS://api.slimhuys.nl/")


def test_http_en_rommel_zijn_onveilig():
    for url in (
        "http://api.slimhuys.nl",
        "api.slimhuys.nl",
        "",
        "https://",
        "ftp://api.slimhuys.nl",
        "https://user:pass@api.slimhuys.nl",
        "https://[::1",
    ):
        assert not sec.is_secure_base_url(url), url


def test_sse_frame_binnen_grens_komt_heel_door():
    buf = sec.SseFrameBuffer(limit=100)
    buf.add('{"a":')
    buf.add("1}")
    assert buf.take() == '{"a":\n1}'
    assert buf.take() is None


def test_sse_frame_boven_grens_wordt_weggegooid_en_daarna_herstelt_het():
    buf = sec.SseFrameBuffer(limit=10)
    for _ in range(1000):
        buf.add("xxxxxxxx")
    assert buf.overflowed
    assert buf.take() is None
    buf.add("{}")
    assert buf.take() == "{}"


def test_code_gebruikt_de_regels():
    flow = (_DIR / "config_flow.py").read_text()
    api = (_DIR / "api.py").read_text()
    init = (_DIR / "__init__.py").read_text()
    assert "is_secure_base_url(self._base_url)" in flow
    assert "SseFrameBuffer()" in api and "data_lines" not in api
    assert "async_register_admin_service(" in init
    assert "hass.services.async_register(\n            DOMAIN, SERVICE_PUSH_READING" not in init


def test_foutmelding_bestaat_in_alle_vertalingen():
    for name in ("strings.json", "translations/en.json", "translations/nl.json"):
        data = json.loads((_DIR / name).read_text())
        assert "insecure_base_url" in data["config"]["error"], name
