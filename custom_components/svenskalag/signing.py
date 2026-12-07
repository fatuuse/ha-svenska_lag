"""Request-signering mot api.innebandy.se (IBIS v2).

Schemat är återskapat från webbklienten stats.innebandy.se:

  1. GET  /v2/api/auth/startkit   -> anonym JWT (accessToken) + apiRoot
  2. POST /v2/api/auth/handshake  -> {"ss": sessionshemlighet, "st": servertid, "vf": ...}
  3. Varje anrop mot /public/... signeras med tre headers:
       X-Timestamp = unixtid i ms (lokal tid + klockoffset från "st"), som sträng
       X-Nonce     = slumpad UUID
       X-Signature = hex(HMAC-SHA256(ss, meddelande))
     där meddelandet är:
       METHOD "\\n" path+query "\\n" timestamp "\\n" nonce "\\n" sha256hex(body)
     body är exakt den text som skickas (tom sträng för GET) och path+query är
     hela sökvägen, t.ex. "/v2/api/public/venues/222222". Handshake-svarets
     session-cookie (.IbisApi.Session) måste skickas med på samtliga anrop –
     servern binder "ss" till den.

Denna modul är medvetet fristående: endast Python-standardbibliotek, inga
importer från övriga paketet och ingen I/O. Den kan därför hållas utanför
delad kod – tas filen bort fortsätter resten av integrationen att importera
(api.py faller då tillbaka till osignerade anrop, vilket API:et avvisar).
"""

from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from typing import Any, Final

HEADER_SIGNATURE: Final = "X-Signature"
HEADER_TIMESTAMP: Final = "X-Timestamp"
HEADER_NONCE: Final = "X-Nonce"
SIGNED_HEADERS: Final = (HEADER_SIGNATURE, HEADER_TIMESTAMP, HEADER_NONCE)


def sha256_hex(text: str) -> str:
    """SHA-256-fingerprint av en text som hexadecimal sträng."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sign_message(
    method: str,
    path: str,
    timestamp: int,
    nonce: str,
    body: str,
    session_secret: str,
) -> str:
    """Räknar ut HMAC-SHA256-signaturen för ett anrop som hexadecimal sträng.

    method     HTTP-verb versalt, t.ex. "GET" eller "POST"
    path       hela pathname+query, t.ex. "/v2/api/public/search?$filter=..."
    timestamp  unixtid i millisekunder (samma värde som X-Timestamp)
    nonce      samma värde som X-Nonce
    body       exakt request-body som text, "" för GET
    """
    message = "\n".join([method, path, str(timestamp), nonce, sha256_hex(body)])
    return hmac.new(
        session_secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def build_signed_headers(
    method: str,
    path: str,
    body: str,
    session_secret: str,
    clock_offset_ms: int = 0,
    *,
    timestamp: int | None = None,
    nonce: str | None = None,
) -> dict[str, str]:
    """Bygger de tre signatur-headrarna för ett anrop.

    clock_offset_ms är skillnaden mellan servertid och lokal tid
    (handshake-svarets "st" minus lokal tid vid mottagningen).
    """
    resolved_timestamp = (
        int(time.time() * 1000) + clock_offset_ms if timestamp is None else timestamp
    )
    resolved_nonce = str(uuid.uuid4()) if nonce is None else nonce
    signature = sign_message(
        method, path, resolved_timestamp, resolved_nonce, body, session_secret
    )
    return {
        HEADER_SIGNATURE: signature,
        HEADER_TIMESTAMP: str(resolved_timestamp),
        HEADER_NONCE: resolved_nonce,
    }


def extract_session(response: dict[str, Any]) -> tuple[str, int, bool]:
    """Plockar ut (sessionshemlighet, klockoffset i ms, verifierad) ur handshake-svaret."""
    secret = response["ss"]
    offset = int(response["st"] - time.time() * 1000)
    verified = bool(response.get("vf", False))
    return secret, offset, verified
