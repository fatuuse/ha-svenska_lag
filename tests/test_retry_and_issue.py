"""Tests for the GET retry and the "site changed" Repairs issue.

Runs with pytest, or directly with: python3 tests/test_retry_and_issue.py
Relies on the shared Home Assistant stubs installed by conftest.py.
"""

from __future__ import annotations

import asyncio
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG_DIR = ROOT / "custom_components" / "svenskalag"

if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "tests"))
    import conftest  # noqa: F401  (installs the stubs as a side effect)

pkg = types.ModuleType("svenskalag")
pkg.__path__ = [str(PKG_DIR)]
sys.modules.setdefault("svenskalag", pkg)

from svenskalag import api
from svenskalag import coordinator as co


class _NoDelay:
    """Run the retry without waiting."""

    def __enter__(self) -> None:
        self._delay = api.RETRY_DELAY
        api.RETRY_DELAY = 0

    def __exit__(self, *exc: object) -> None:
        api.RETRY_DELAY = self._delay


def _flaky(errors: list[Exception]):
    calls = {"n": 0}

    async def get() -> str:
        calls["n"] += 1
        if errors:
            raise errors.pop(0)
        return "ok"

    return get, calls


def test_transient_error_is_retried_once() -> None:
    with _NoDelay():
        get, calls = _flaky([api.SvenskalagTransientError("reset")])
        assert asyncio.run(api.async_get_with_retry(get, "x")) == "ok"
        assert calls["n"] == 2


def test_second_transient_error_is_raised() -> None:
    with _NoDelay():
        get, calls = _flaky(
            [api.SvenskalagTransientError("a"), api.SvenskalagTransientError("b")]
        )
        try:
            asyncio.run(api.async_get_with_retry(get, "x"))
        except api.SvenskalagTransientError as err:
            assert str(err) == "b"
        else:
            raise AssertionError("expected an error")
        assert calls["n"] == 2


def test_other_errors_are_not_retried() -> None:
    for error in (api.SvenskalagError("404"), api.SvenskalagAuthError("401")):
        get, calls = _flaky([error])
        try:
            asyncio.run(api.async_get_with_retry(get, "x"))
        except api.SvenskalagError:
            pass
        else:
            raise AssertionError("expected an error")
        assert calls["n"] == 1


def _coordinator(created: list, deleted: list) -> co.SvenskalagCoordinator:
    coordinator = object.__new__(co.SvenskalagCoordinator)
    coordinator.hass = object()
    coordinator.team_slug = "exempelklubb-p15"
    coordinator.config_entry = types.SimpleNamespace(title="Konto")
    coordinator._site_issue_id = "site_changed_sub1"
    coordinator._site_issue_open = False
    co.ir.async_create_issue = lambda *a, **k: created.append((a, k))
    co.ir.async_delete_issue = lambda *a, **k: deleted.append(a)
    return coordinator


def test_site_issue_is_opened_once_and_closed_once() -> None:
    created: list = []
    deleted: list = []
    coordinator = _coordinator(created, deleted)

    coordinator._close_site_issue()
    assert deleted == []

    coordinator._open_site_issue()
    coordinator._open_site_issue()
    assert len(created) == 1
    args, kwargs = created[0]
    assert args[2] == "site_changed_sub1"
    assert kwargs["translation_key"] == "site_changed"
    assert kwargs["translation_placeholders"] == {"team": "exempelklubb-p15"}

    coordinator._close_site_issue()
    coordinator._close_site_issue()
    assert len(deleted) == 1
    assert deleted[0][2] == "site_changed_sub1"


def test_site_changed_is_a_svenskalag_error() -> None:
    # The coordinator still turns it into UpdateFailed like any other error.
    assert issubclass(api.SiteChangedError, api.SvenskalagError)
    assert not issubclass(api.SiteChangedError, api.SvenskalagTransientError)


def _run() -> None:
    for test in (
        test_transient_error_is_retried_once,
        test_second_transient_error_is_raised,
        test_other_errors_are_not_retried,
        test_site_issue_is_opened_once_and_closed_once,
        test_site_changed_is_a_svenskalag_error,
    ):
        test()
        print(f"PASS {test.__name__}")


if __name__ == "__main__":
    _run()
