"""Read numbers from the admin SMS page and the "Kallelser" page.

No Home Assistant imports, so it can be tested alone.
"""

from __future__ import annotations

import html
import re
from typing import Any

_SMS_RE = re.compile(
    r"(\d+)\s+gratis-SMS[^<]*?\+\s*(\d+)\s+k\w{1,3}pta\s+SMS",
    re.IGNORECASE,
)
_AUTHENTICATED_RE = re.compile(r"isAuthenticated\s*:\s*true")
# "Mina sidor > Kallelser": one submenu link per person on the account, each
# ending in the number of invitations that person has left to answer, e.g.
# <div class="cp-submenu"><a href="...">Till mig (2)</a><a ...>Name (1)</a></div>
_INVITE_SUBMENU_RE = re.compile(
    r'<div[^>]*class="[^"]*\bcp-submenu\b[^"]*"[^>]*>(.*?)</div>', re.DOTALL
)
_INVITE_COUNT_RE = re.compile(r">\s*([^<]*?)\s*\((\d+)\)\s*</a>")


def page_is_authenticated(page: str) -> bool:
    """Whether the page's own script says the visitor is signed in."""
    return _AUTHENTICATED_RE.search(page) is not None


def parse_admin_page(page: str) -> dict[str, Any] | None:
    """Return the SMS balance, or None if the page is not an authenticated admin page.

    Only counts are read. Names and other personal data are never touched.
    """
    if not _AUTHENTICATED_RE.search(page):
        return None

    text = html.unescape(page)
    sms = _SMS_RE.search(text)
    result: dict[str, Any] = {
        "sms_free": int(sms.group(1)) if sms else None,
        "sms_bought": int(sms.group(2)) if sms else None,
    }
    if all(value is None for value in result.values()):
        return None
    return result


def parse_invitations_by_person(page: str) -> dict[str, int] | None:
    """Invitations left to answer, per person on the account.

    Keyed by the name as the submenu shows it ("Till mig", then each linked
    child's first name). None when the submenu is missing (logged out, or
    the page changed).
    """
    submenu = _INVITE_SUBMENU_RE.search(page)
    if submenu is None:
        return None
    per_person: dict[str, int] = {}
    for raw_name, count in _INVITE_COUNT_RE.findall(submenu.group(1)):
        name = html.unescape(raw_name).strip() or f"Person {len(per_person) + 1}"
        per_person[name] = per_person.get(name, 0) + int(count)
    return per_person or None


def parse_invitations_page(page: str) -> int | None:
    """Invitations left to answer, summed over everyone on the account."""
    per_person = parse_invitations_by_person(page)
    return sum(per_person.values()) if per_person is not None else None
