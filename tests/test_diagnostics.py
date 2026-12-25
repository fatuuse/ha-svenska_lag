"""Diagnostics must never contain passwords, tokens, usernames or cookies.

Runs with pytest, or directly with: python3 tests/test_diagnostics.py
Relies on the shared Home Assistant stubs installed by conftest.py.
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import sys
import types
from datetime import UTC, datetime, timedelta

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG_DIR = ROOT / "custom_components" / "svenskalag"

if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "tests"))
    import conftest  # noqa: F401  (installs the stubs as a side effect)

if "homeassistant.components.diagnostics" not in sys.modules:
    diag_stub = types.ModuleType("homeassistant.components.diagnostics")

    def async_redact_data(data: dict, to_redact: set) -> dict:
        return {k: ("**REDACTED**" if k in to_redact else v) for k, v in data.items()}

    diag_stub.async_redact_data = async_redact_data
    sys.modules["homeassistant.components.diagnostics"] = diag_stub

pkg = types.ModuleType("svenskalag")
pkg.__path__ = [str(PKG_DIR)]
sys.modules.setdefault("svenskalag", pkg)

from svenskalag import diagnostics

SECRETS = ("hemligt-losen", "testanvandare", "slc_testnyckel", "kaka-123")


def _coordinator() -> types.SimpleNamespace:
    api = types.SimpleNamespace(
        last_report={"admin": {"pending_invites": 1}, "activity_pages": []},
        # Must never be read by diagnostics.
        export_session=lambda: {"cookie": "kaka-123"},
    )
    data = types.SimpleNamespace(
        activities=[
            {
                "type": "Träning",
                "is_game": False,
                "start": datetime(2026, 12, 1, 18, tzinfo=UTC),
                "cancelled": False,
                "attending_count": 3,
                "recipients": 5,
                "invited_at": None,
                "title": "Träning i exempelhallen",
            }
        ],
        upcoming_count=1,
        needs_reply=[],
    )
    return types.SimpleNamespace(
        team_slug="exempelklubb-p15",
        api=api,
        subentry_id="sub1",
        last_update_success=True,
        update_interval=timedelta(hours=1),
        last_exception=None,
        data=data,
    )


def test_diagnostics_redacts_secrets() -> None:
    entry = types.SimpleNamespace(
        data={
            "username": "testanvandare",
            "password": "hemligt-losen",
            "token": "slc_testnyckel",
            "domain": "exempelklubb.example",
        },
        options={"allow_automations": False},
        subentries={"sub1": types.SimpleNamespace(data={"team_slug": "p15"})},
        runtime_data={"sub1": _coordinator()},
    )
    result = asyncio.run(diagnostics.async_get_config_entry_diagnostics(None, entry))
    dumped = json.dumps(result, default=str)
    for secret in SECRETS:
        assert secret not in dumped, secret
    # Titles and places are left out too.
    assert "exempelhallen" not in dumped
    assert result["entry"]["data"]["password"] == "**REDACTED**"


if __name__ == "__main__":
    test_diagnostics_redacts_secrets()
    print("PASS test_diagnostics_redacts_secrets")
