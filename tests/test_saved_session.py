"""Login cookies are saved and reused after a restart.

Runs with pytest, or directly with: python3 tests/test_unreadable_pages.py
Home Assistant and aiohttp are stubbed if they are not installed. All slugs
and ids below are invented.
"""

from __future__ import annotations

import asyncio
import pathlib
import sys
import types
from datetime import UTC, date, datetime
from http.cookies import Morsel, SimpleCookie

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG_DIR = ROOT / "custom_components" / "svenskalag"


def _load_web_client():
    try:
        import homeassistant.util.dt  # noqa: F401
    except ImportError:
        ha = types.ModuleType("homeassistant")
        util = types.ModuleType("homeassistant.util")
        dt = types.ModuleType("homeassistant.util.dt")
        dt.now = lambda: None
        dt.get_default_time_zone = lambda: None
        dt.parse_datetime = lambda value: None
        util.dt = dt
        sys.modules.update(
            {
                "homeassistant": ha,
                "homeassistant.util": util,
                "homeassistant.util.dt": dt,
            }
        )
    try:
        import aiohttp
    except ImportError:
        aiohttp = types.ModuleType("aiohttp")
        aiohttp.ClientError = type("ClientError", (Exception,), {})
        aiohttp.ClientSession = object
        aiohttp.ClientTimeout = lambda **kwargs: None
        aiohttp.CookieJar = object
        sys.modules["aiohttp"] = aiohttp

    pkg = types.ModuleType("svenskalag")
    pkg.__path__ = [str(PKG_DIR)]
    sys.modules.setdefault("svenskalag", pkg)
    from svenskalag import web_client

    return web_client


wc = _load_web_client()

DOMAIN = "www.exempelklubb.se"
TEAM = "exempelklubb-innebandy-innebandyp2016"
NOW = datetime(2026, 12, 11, 8, 0, tzinfo=UTC)


class _Jar:
    """Just enough of aiohttp's CookieJar: iterate Morsels, update_cookies."""

    def __init__(self) -> None:
        self.cookies: dict[tuple[str, str], Morsel] = {}

    def __iter__(self):
        return iter(list(self.cookies.values()))

    def update_cookies(self, cookies: SimpleCookie) -> None:
        for name, morsel in cookies.items():
            self.cookies[(morsel["domain"], name)] = morsel

    def value(self, name: str) -> str | None:
        for (_, key), morsel in self.cookies.items():
            if key == name:
                return morsel.value
        return None


class _Session:
    def __init__(self) -> None:
        self.cookie_jar = _Jar()


class _Site(wc.SvenskalagWebClient):
    """The real login and month-page logic against a canned site."""

    def __init__(self, valid_session: str = "giltig") -> None:
        super().__init__(_Session(), DOMAIN, TEAM, "u", "p")  # type: ignore[arg-type]
        self.valid_session = valid_session
        self.fetched: list[str] = []

    def _set_cookie(self, name: str, value: str, domain: str = DOMAIN) -> None:
        cookie: SimpleCookie = SimpleCookie()
        cookie[name] = value
        cookie[name]["domain"] = domain
        cookie[name]["path"] = "/"
        self._session.cookie_jar.update_cookies(cookie)

    async def _fetch(self, url, post_data=None):
        self.fetched.append(url)
        if url.endswith("/logga-in"):
            self._set_cookie("sess", self.valid_session)
            self._set_cookie("annan", "x", domain="annan.example")
            return url, "{}"
        if self._session.cookie_jar.value("sess") != self.valid_session:
            return f"https://{DOMAIN}/{TEAM}/logga-in", "<html>Logga in</html>"
        return url, "<html><body>Logga ut</body></html>"


def _run(client: _Site):
    wc.dt_util.now = lambda: NOW
    wc.dt_util.get_default_time_zone = lambda: UTC
    return asyncio.run(
        client.async_get_my_activities(date(2026, 12, 10), date(2027, 6, 1))
    )


def _logins(client: _Site) -> int:
    return sum(url.endswith("/logga-in") for url in client.fetched)


def test_saved_cookies_skip_the_login_after_a_restart():
    first = _Site()
    _run(first)
    assert _logins(first) == 1
    saved = first.export_session()
    assert [c["name"] for c in saved] == ["sess"]  # other sites' cookies stay out

    restarted = _Site()
    restarted.import_session(saved)
    _run(restarted)
    assert _logins(restarted) == 0
    assert restarted.last_report["session_restored"] is True


def test_expired_saved_cookies_lead_to_a_normal_login():
    first = _Site(valid_session="gammal")
    _run(first)
    saved = first.export_session()

    restarted = _Site(valid_session="ny")  # the site no longer accepts "gammal"
    restarted.import_session(saved)
    _run(restarted)
    assert _logins(restarted) == 1
    assert restarted.last_report["session_restored"] is False


def test_nothing_is_saved_before_a_login():
    assert _Site().export_session() == []


def test_bad_or_foreign_saved_cookies_are_ignored():
    client = _Site()
    client.import_session(
        [
            {"name": "sess", "value": "giltig", "domain": "annan.example"},
            {"name": "trasig"},
            "inte en cookie",  # type: ignore[list-item]
        ]
    )
    assert list(client._session.cookie_jar) == []
    _run(client)
    assert _logins(client) == 1


class _Resp:
    def __init__(self, url, status=200):
        self.url = url
        self.status = status

    async def text(self):
        return "<html>Ingen behörighet</html>"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class _RedirectSession(_Session):
    def __init__(self, final_url, status=200):
        super().__init__()
        self.final_url = final_url
        self.status = status

    def get(self, url, timeout=None):
        return _Resp(self.final_url, self.status)


def test_fetch_raises_no_access_on_redirect_and_403():
    denied = f"https://{DOMAIN}/{TEAM}/admin/ingen-behorighet?returnUrl=x"
    for session in (_RedirectSession(denied), _RedirectSession("https://x/y", 403)):
        client = wc.SvenskalagWebClient(session, DOMAIN, TEAM, "u", "p")  # type: ignore[arg-type]
        try:
            asyncio.run(client._fetch(f"https://{DOMAIN}/{TEAM}/sms/skicka"))
        except wc.NoAccess:
            pass
        else:
            raise AssertionError("expected NoAccess")


if __name__ == "__main__":
    import inspect

    tests = [
        f
        for name, f in sorted(globals().items())
        if name.startswith("test_") and inspect.isfunction(f)
    ]
    for test in tests:
        test()
    print("All tests passed")
