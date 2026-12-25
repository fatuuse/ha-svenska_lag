"""Login, HTTP calls and saved cookies for a Svenskalag team site.

SvenskalagWebClient builds on WebAuth; the pages themselves are read there.
"""

from __future__ import annotations

import json
import logging
import time
from http.cookies import CookieError, SimpleCookie
from typing import Final

import aiohttp
from homeassistant.util import dt as dt_util

from .api import (
    SvenskalagAuthError,
    SvenskalagError,
    SvenskalagTransientError,
    async_get_with_retry,
)
from .web_pages import MONTHS_SV

_LOGGER = logging.getLogger(__name__)

# Where the site sends a logged-in user who may not open an admin page.
_NO_ACCESS_MARK: Final = "/admin/ingen-behorighet"


class NoAccess(SvenskalagError):
    """The account may not open this page (not an admin for the team)."""


class WebAuth:
    """The team site's session: logging in, fetching pages, keeping cookies.

    The attributes are set by SvenskalagWebClient.__init__.
    """

    _session: aiohttp.ClientSession
    _domain: str
    _team_slug: str
    _username: str
    _password: str
    _logged_in: bool
    _session_restored: bool
    _verified_month_cache: tuple[int, int, str, str] | None

    def _url(self, path: str) -> str:
        return f"https://{self._domain}/{self._team_slug}/{path}"

    def _month_url(self, year: int, month: int) -> str:
        return self._url(f"kalender/{year}/{MONTHS_SV[month - 1]}")

    async def _fetch(
        self, url: str, post_data: dict[str, str] | None = None
    ) -> tuple[str, str]:
        """Return (final_url, body). Raises SvenskalagError on failure.

        A GET is tried once more after a network error or 5xx; a POST
        (login, SMS, reply) never is, so nothing is sent twice.
        """
        if post_data is None:
            return await async_get_with_retry(lambda: self._fetch_once(url, None), url)
        return await self._fetch_once(url, post_data)

    async def _fetch_once(
        self, url: str, post_data: dict[str, str] | None
    ) -> tuple[str, str]:
        timeout = aiohttp.ClientTimeout(total=30)
        method = "GET" if post_data is None else "POST"
        started = time.monotonic()
        try:
            request = (
                self._session.get(url, timeout=timeout)
                if post_data is None
                else self._session.post(url, data=post_data, timeout=timeout)
            )
            async with request as resp:
                text = await resp.text()
                _LOGGER.debug(
                    "%s %s -> %s, %d bytes, %.0f ms",
                    method,
                    url,
                    resp.status,
                    len(text),
                    (time.monotonic() - started) * 1000,
                )
                if resp.status in (401, 403):
                    raise NoAccess(f"HTTP {resp.status} från {url}")
                if resp.status >= 500:
                    raise SvenskalagTransientError(f"HTTP {resp.status} från {url}")
                if resp.status >= 400:
                    raise SvenskalagError(f"HTTP {resp.status} från {url}")
                if _NO_ACCESS_MARK in str(resp.url):
                    raise NoAccess(f"Ingen behörighet till {url}")
                return str(resp.url), text
        except SvenskalagError:
            raise
        except (aiohttp.ClientError, TimeoutError) as err:
            raise SvenskalagTransientError(
                f"Anropet till {url} misslyckades: {err}"
            ) from err

    @staticmethod
    def _is_authenticated(final_url: str, html: str) -> bool:
        # Same check as the scraper: a logged-in page has "Logga ut" and is not the login URL.
        return "Logga ut" in html and "logga-in" not in final_url.lower()

    async def async_login(self) -> None:
        self._logged_in = False
        self._session_restored = False
        _, body = await self._fetch(
            self._url("logga-in"),
            post_data={"UserName": self._username, "UserPass": self._password},
        )
        try:
            payload = json.loads(body)
        except ValueError as err:
            raise SvenskalagError("Inloggningssvaret var inte JSON") from err
        if isinstance(payload, dict) and payload.get("error"):
            raise SvenskalagAuthError(str(payload["error"]))

        today = dt_util.now().date()
        final_url, html = await self._fetch(self._month_url(today.year, today.month))
        if not self._is_authenticated(final_url, html):
            raise SvenskalagAuthError("Inloggningen godkändes inte av sajten")
        self._logged_in = True
        # The caller is about to fetch this same month again; hand it the page
        # we just verified with instead of making it fetch it a second time.
        self._verified_month_cache = (today.year, today.month, final_url, html)
        _LOGGER.debug("Login accepted for team %s on %s", self._team_slug, self._domain)

    def _domain_matches(self, cookie_domain: str) -> bool:
        cookie_domain = cookie_domain.lstrip(".").lower()
        own = self._domain.lower()
        return bool(cookie_domain) and (
            own == cookie_domain or own.endswith(f".{cookie_domain}")
        )

    def export_session(self) -> list[dict[str, str]]:
        """This site's login cookies, for reuse after a restart.

        Saved in Home Assistant's .storage next to the account's password;
        never logged or shown in diagnostics.
        """
        jar = getattr(self._session, "cookie_jar", None)
        if not self._logged_in or jar is None:
            return []
        return [
            {
                "name": morsel.key,
                "value": morsel.value,
                "domain": morsel["domain"],
                "path": morsel["path"] or "/",
            }
            for morsel in jar
            if self._domain_matches(morsel["domain"])
        ]

    def import_session(self, cookies: list[dict[str, str]]) -> None:
        """Restore cookies saved by export_session.

        The client then counts as logged in; if the site no longer accepts
        the cookies, the first calendar page shows it and a normal login
        follows (see _fetch_month_links).
        """
        jar = getattr(self._session, "cookie_jar", None)
        if jar is None or not isinstance(cookies, list):
            return
        restored: SimpleCookie = SimpleCookie()
        for item in cookies:
            try:
                name, value, domain = item["name"], item["value"], item["domain"]
                if not self._domain_matches(domain):
                    continue
                restored[name] = value
            except (KeyError, TypeError, AttributeError, CookieError):
                continue
            restored[name]["domain"] = domain
            restored[name]["path"] = item.get("path") or "/"
        if not restored:
            return
        jar.update_cookies(restored)
        self._logged_in = True
        self._session_restored = True

    @property
    def logged_in(self) -> bool:
        """Whether this client holds a login that worked."""
        return self._logged_in
