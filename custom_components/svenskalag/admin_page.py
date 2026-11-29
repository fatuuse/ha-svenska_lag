"""Read numbers from the admin SMS page. No Home Assistant imports, so it can be tested alone."""

from __future__ import annotations

import html
import re
from typing import Any

_SMS_RE = re.compile(
    r"(\d+)\s+gratis-SMS[^<]*?\+\s*(\d+)\s+k\w{1,3}pta\s+SMS",
    re.IGNORECASE,
)
_AUTHENTICATED_RE = re.compile(r"isAuthenticated\s*:\s*true")


def _number(pattern: str, text: str) -> int | None:
    match = re.search(pattern, text)
    return int(match.group(1)) if match else None


def parse_admin_page(page: str) -> dict[str, Any] | None:
    """Return the admin numbers, or None if the page is not an authenticated admin page.

    The numbers come from the SMS balance text and from the page's embedded data.
    Only counts are read. Names and other personal data are never touched.
    """
    if not _AUTHENTICATED_RE.search(page):
        return None

    text = html.unescape(page)
    sms = _SMS_RE.search(text)
    result: dict[str, Any] = {
        "sms_free": int(sms.group(1)) if sms else None,
        "sms_bought": int(sms.group(2)) if sms else None,
        "new_applications": _number(r"newApplicationCount\s*:\s*(\d+)", text),
        "pending_invites": _number(r"pendingInvites\s*:\s*(\d+)", text),
    }
    if all(value is None for value in result.values()):
        return None
    return result
