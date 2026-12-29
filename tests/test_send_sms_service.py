"""Tests for the admin-only permission check around the send_sms service.

These exercise _async_handle_send_sms's permission and validation logic with
lightweight stand-ins for Home Assistant's hass/call objects, since the real
homeassistant package is not installed in this test environment. Run with:
python3 tests/test_send_sms_service.py
"""

from __future__ import annotations

import asyncio
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "svenskalag"


def _install_ha_stubs():
    if "homeassistant" in sys.modules:
        return

    ha = types.ModuleType("homeassistant")

    config_entries = types.ModuleType("homeassistant.config_entries")

    class ConfigEntry:
        pass

    config_entries.ConfigEntry = ConfigEntry

    class ConfigEntryState:
        LOADED = "loaded"

    config_entries.ConfigEntryState = ConfigEntryState

    const = types.ModuleType("homeassistant.const")

    class Platform:
        SENSOR = "sensor"
        BINARY_SENSOR = "binary_sensor"
        BUTTON = "button"
        CALENDAR = "calendar"

    const.Platform = Platform

    core = types.ModuleType("homeassistant.core")

    class ServiceCall:
        def __init__(self, data, user_id=None):
            self.data = data
            self.context = types.SimpleNamespace(user_id=user_id)

    class HomeAssistant:
        pass

    core.ServiceCall = ServiceCall
    core.HomeAssistant = HomeAssistant
    core.callback = lambda func: func

    exceptions = types.ModuleType("homeassistant.exceptions")

    class HomeAssistantError(Exception):
        # Like the real class: a translated message by key, or plain text.
        def __init__(
            self,
            *args: object,
            translation_domain: str | None = None,
            translation_key: str | None = None,
            translation_placeholders: dict[str, str] | None = None,
        ) -> None:
            super().__init__(*(args or (translation_key,)))
            self.translation_domain = translation_domain
            self.translation_key = translation_key
            self.translation_placeholders = translation_placeholders

    class ServiceValidationError(HomeAssistantError):
        pass

    class ConfigEntryError(HomeAssistantError):
        pass

    class ConfigEntryAuthFailed(HomeAssistantError):
        pass

    exceptions.HomeAssistantError = HomeAssistantError
    exceptions.ServiceValidationError = ServiceValidationError
    exceptions.ConfigEntryError = ConfigEntryError
    exceptions.ConfigEntryAuthFailed = ConfigEntryAuthFailed

    helpers = types.ModuleType("homeassistant.helpers")
    cv = types.ModuleType("homeassistant.helpers.config_validation")
    cv.string = str
    cv.boolean = bool
    cv.config_entry_only_config_schema = lambda domain: dict
    dr_mod = types.ModuleType("homeassistant.helpers.device_registry")
    dr_mod.async_get = lambda hass: None
    aiohttp_client = types.ModuleType("homeassistant.helpers.aiohttp_client")
    aiohttp_client.async_get_clientsession = lambda hass: None
    typing_mod = types.ModuleType("homeassistant.helpers.typing")
    typing_mod.ConfigType = dict

    issue_registry = types.ModuleType("homeassistant.helpers.issue_registry")

    class IssueSeverity:
        ERROR = "error"
        WARNING = "warning"

    issue_registry.IssueSeverity = IssueSeverity
    issue_registry.async_create_issue = lambda *a, **k: None

    entity_registry = types.ModuleType("homeassistant.helpers.entity_registry")
    entity_registry.async_get = lambda hass: None

    storage = types.ModuleType("homeassistant.helpers.storage")

    class Store:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, hass, version, key):
            self.key = key

    storage.Store = Store

    update_coordinator = types.ModuleType("homeassistant.helpers.update_coordinator")

    class UpdateFailed(HomeAssistantError):
        pass

    class DataUpdateCoordinator:
        def __class_getitem__(cls, item):
            return cls

        def __init__(
            self, hass, logger, *, config_entry=None, name=None, update_interval=None
        ):
            self.hass = hass
            self.config_entry = config_entry
            self.update_interval = update_interval

    update_coordinator.UpdateFailed = UpdateFailed
    update_coordinator.DataUpdateCoordinator = DataUpdateCoordinator

    util = types.ModuleType("homeassistant.util")
    dt = types.ModuleType("homeassistant.util.dt")
    dt.now = lambda: None
    dt.get_default_time_zone = lambda: None
    dt.parse_datetime = lambda v: None
    util.dt = dt

    components = types.ModuleType("homeassistant.components")
    recorder = types.ModuleType("homeassistant.components.recorder")
    recorder_models = types.ModuleType("homeassistant.components.recorder.models")

    class StatisticData(dict):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)

    class StatisticMetaData(dict):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)

    class StatisticMeanType:
        ARITHMETIC = "arithmetic"

    recorder_models.StatisticData = StatisticData
    recorder_models.StatisticMetaData = StatisticMetaData
    recorder_models.StatisticMeanType = StatisticMeanType
    recorder_statistics = types.ModuleType(
        "homeassistant.components.recorder.statistics"
    )
    recorder_statistics.async_add_external_statistics = lambda *a, **k: None

    sys.modules.update(
        {
            "homeassistant": ha,
            "homeassistant.config_entries": config_entries,
            "homeassistant.const": const,
            "homeassistant.core": core,
            "homeassistant.exceptions": exceptions,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.config_validation": cv,
            "homeassistant.helpers.device_registry": dr_mod,
            "homeassistant.helpers.aiohttp_client": aiohttp_client,
            "homeassistant.helpers.typing": typing_mod,
            "homeassistant.helpers.issue_registry": issue_registry,
            "homeassistant.helpers.update_coordinator": update_coordinator,
            "homeassistant.helpers.entity_registry": entity_registry,
            "homeassistant.helpers.storage": storage,
            "homeassistant.util": util,
            "homeassistant.util.dt": dt,
            "homeassistant.components": components,
            "homeassistant.components.recorder": recorder,
            "homeassistant.components.recorder.models": recorder_models,
            "homeassistant.components.recorder.statistics": recorder_statistics,
        }
    )

    # aiohttp stub, same as the other test files use
    if "aiohttp" not in sys.modules:
        aiohttp = types.ModuleType("aiohttp")
        aiohttp.ClientError = type("ClientError", (Exception,), {})
        aiohttp.ClientSession = object
        aiohttp.ClientTimeout = lambda **k: None
        aiohttp.CookieJar = object
        sys.modules["aiohttp"] = aiohttp

    if "voluptuous" not in sys.modules:
        vol = types.ModuleType("voluptuous")

        class Schema:
            def __init__(self, *a, **k):
                pass

        vol.Schema = Schema
        vol.Required = lambda key: key
        vol.In = lambda choices: choices
        vol.All = lambda *a: a
        vol.Length = lambda **k: k
        vol.Boolean = lambda: None
        vol.Optional = lambda key, **k: key
        vol.Coerce = lambda typ: typ
        vol.Range = lambda **k: k
        sys.modules["voluptuous"] = vol


_install_ha_stubs()

pkg = types.ModuleType("svenskalag")
pkg.__path__ = [str(PKG)]
sys.modules.setdefault("svenskalag", pkg)

from homeassistant.core import ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from svenskalag import services


class FakeAuth:
    """Stands in for hass.auth."""

    def __init__(self, users: dict[str, object]) -> None:
        self._users = users

    async def async_get_user(self, user_id):
        return self._users.get(user_id)


class FakeUser:
    def __init__(self, is_admin: bool) -> None:
        self.is_admin = is_admin


class FakeHass:
    def __init__(self, auth: FakeAuth) -> None:
        self.auth = auth


def _call(data, user_id=None):
    return ServiceCall(data, user_id=user_id)


def _run(coro):
    return asyncio.run(coro)


def _base_data(**overrides):
    data = {
        "device_id": "dev1",
        "recipient_type": "players",
        "message": "Hej!",
        "sender_no": "070-000 00 00",
        "confirm": True,
    }
    data.update(overrides)
    return data


def _with_coordinator(coordinator, func):
    orig = services._find_coordinator
    services._find_coordinator = lambda hass, device_id: coordinator
    try:
        return func()
    finally:
        services._find_coordinator = orig


def test_no_user_context_is_refused():
    """An automation (no user) is refused while the login doesn't allow it."""

    class NotAllowed:
        allow_automations = False

    for coordinator in (None, NotAllowed()):
        hass = FakeHass(FakeAuth({}))
        call = _call(_base_data(), user_id=None)
        try:
            _with_coordinator(
                coordinator,
                lambda hass=hass, call=call: _run(
                    services._async_handle_send_sms(hass, call)
                ),
            )
        except ServiceValidationError as err:
            assert err.translation_key == "sms_needs_user"
        else:
            raise AssertionError("expected ServiceValidationError")


def test_automation_allowed_by_the_login_gets_past_the_user_check():
    sent: list[str] = []

    class FakeApi:
        supports_admin = True

        async def async_send_sms(self, recipient_type, message, *, team_id, sender_no):
            sent.append(message)

    class FakeData:
        team_id = 900

    class Allowed:
        allow_automations = True
        stats_key = "team1"
        team_slug = "team1"
        api = FakeApi()
        data = FakeData()

        async def async_refresh_sms_balance(self):
            pass

    hass = FakeHass(FakeAuth({}))
    _with_coordinator(
        Allowed(),
        lambda: _run(
            services._async_handle_send_sms(hass, _call(_base_data(), user_id=None))
        ),
    )
    assert sent == ["Hej!"]


def test_automation_allowed_still_needs_confirm():
    class Allowed:
        allow_automations = True

    hass = FakeHass(FakeAuth({}))
    call = _call(_base_data(confirm=False), user_id=None)
    try:
        _with_coordinator(
            Allowed(), lambda: _run(services._async_handle_send_sms(hass, call))
        )
    except ServiceValidationError as err:
        assert err.translation_key == "sms_needs_confirm"
    else:
        raise AssertionError("expected ServiceValidationError")


def test_allowing_automations_does_not_let_non_admin_users_in():
    class Allowed:
        allow_automations = True

    hass = FakeHass(FakeAuth({"user": FakeUser(is_admin=False)}))
    call = _call(_base_data(), user_id="user")
    try:
        _with_coordinator(
            Allowed(), lambda: _run(services._async_handle_send_sms(hass, call))
        )
    except ServiceValidationError as err:
        assert err.translation_key == "sms_needs_admin"
    else:
        raise AssertionError("expected ServiceValidationError")


def test_non_admin_user_is_refused():
    hass = FakeHass(FakeAuth({"u1": FakeUser(is_admin=False)}))
    call = _call(_base_data(), user_id="u1")
    try:
        _run(services._async_handle_send_sms(hass, call))
    except ServiceValidationError as err:
        assert err.translation_key == "sms_needs_admin"
        return
    raise AssertionError("expected ServiceValidationError")


def test_unknown_user_id_is_refused():
    hass = FakeHass(FakeAuth({}))
    call = _call(_base_data(), user_id="ghost")
    try:
        _run(services._async_handle_send_sms(hass, call))
    except ServiceValidationError:
        return
    raise AssertionError("expected ServiceValidationError")


def test_admin_without_confirm_is_refused_before_any_device_lookup():
    hass = FakeHass(FakeAuth({"admin": FakeUser(is_admin=True)}))
    call = _call(_base_data(confirm=False), user_id="admin")
    try:
        _run(services._async_handle_send_sms(hass, call))
    except ServiceValidationError as err:
        assert err.translation_key == "sms_needs_confirm"
        return
    raise AssertionError("expected ServiceValidationError")


def test_admin_with_confirm_but_unknown_device_is_refused():
    hass = FakeHass(FakeAuth({"admin": FakeUser(is_admin=True)}))
    # _find_coordinator will return None since no real device registry is set up.
    orig = services._find_coordinator
    services._find_coordinator = lambda hass, device_id: None
    try:
        call = _call(_base_data(), user_id="admin")
        try:
            _run(services._async_handle_send_sms(hass, call))
        except ServiceValidationError as err:
            assert err.translation_key == "team_not_found"
            return
        raise AssertionError("expected ServiceValidationError")
    finally:
        services._find_coordinator = orig


def test_admin_confirmed_known_device_but_non_admin_capable_api_is_refused():
    class FakeCoordinator:
        stats_key = "team1"
        team_slug = "team1"

        class api:
            supports_admin = False

    hass = FakeHass(FakeAuth({"admin": FakeUser(is_admin=True)}))
    orig = services._find_coordinator
    services._find_coordinator = lambda hass, device_id: FakeCoordinator()
    try:
        call = _call(_base_data(), user_id="admin")
        try:
            _run(services._async_handle_send_sms(hass, call))
        except ServiceValidationError as err:
            assert err.translation_key == "sms_needs_web_login"
            return
        raise AssertionError("expected ServiceValidationError")
    finally:
        services._find_coordinator = orig


def test_admin_confirmed_but_team_id_not_known_yet_is_refused():
    class FakeApi:
        supports_admin = True

    class FakeData:
        team_id = None

    class FakeCoordinator:
        stats_key = "team1"
        team_slug = "team1"
        api = FakeApi()
        data = FakeData()

    hass = FakeHass(FakeAuth({"admin": FakeUser(is_admin=True)}))
    orig = services._find_coordinator
    services._find_coordinator = lambda hass, device_id: FakeCoordinator()
    try:
        call = _call(_base_data(), user_id="admin")
        try:
            _run(services._async_handle_send_sms(hass, call))
        except ServiceValidationError as err:
            assert err.translation_key == "team_id_unknown"
            return
        raise AssertionError("expected ServiceValidationError")
    finally:
        services._find_coordinator = orig


def test_admin_confirmed_known_device_wraps_the_send_error():
    class FakeApi:
        supports_admin = True

        async def async_send_sms(self, recipient_type, message, *, team_id, sender_no):
            from svenskalag.api import SvenskalagError

            assert team_id == 51754
            assert sender_no == "070-000 00 00"
            raise SvenskalagError("could not send")

    class FakeData:
        team_id = 51754

    class FakeCoordinator:
        stats_key = "team1"
        team_slug = "team1"
        api = FakeApi()
        data = FakeData()

    hass = FakeHass(FakeAuth({"admin": FakeUser(is_admin=True)}))
    orig = services._find_coordinator
    services._find_coordinator = lambda hass, device_id: FakeCoordinator()
    try:
        call = _call(_base_data(), user_id="admin")
        try:
            _run(services._async_handle_send_sms(hass, call))
        except HomeAssistantError as err:
            assert err.translation_key == "sms_failed"
            assert err.translation_placeholders == {"error": "could not send"}
            return
        raise AssertionError("expected HomeAssistantError")
    finally:
        services._find_coordinator = orig


def test_successful_send_reads_the_sms_balance_again():
    sent: list[str] = []
    refreshed: list[bool] = []

    class FakeApi:
        supports_admin = True

        async def async_send_sms(self, recipient_type, message, *, team_id, sender_no):
            sent.append(message)

    class FakeData:
        team_id = 900

    class FakeCoordinator:
        stats_key = "team1"
        team_slug = "team1"
        api = FakeApi()
        data = FakeData()

        async def async_refresh_sms_balance(self):
            refreshed.append(True)

    hass = FakeHass(FakeAuth({"admin": FakeUser(is_admin=True)}))
    orig = services._find_coordinator
    services._find_coordinator = lambda hass, device_id: FakeCoordinator()
    try:
        _run(
            services._async_handle_send_sms(hass, _call(_base_data(), user_id="admin"))
        )
    finally:
        services._find_coordinator = orig
    assert len(sent) == 1
    assert refreshed == [True]


# --- reply ------------------------------------------------------------------


def _reply_data(**overrides):
    data = {
        "device_id": "dev1",
        "activity_id": 81000001,
        "response": "attending",
        "confirm": True,
    }
    data.update(overrides)
    return data


class _ReplyData:
    def __init__(self) -> None:
        self.activities = [{"id": 81000001}]


def _reply_coordinator(api):
    applied: list[tuple[int, list]] = []

    class FakeCoordinator:
        stats_key = "team1"
        team_slug = "team1"
        data = _ReplyData()

        def async_apply_member_replies(self, activity_id, replies):
            applied.append((activity_id, replies))

    coordinator = FakeCoordinator()
    coordinator.api = api
    return coordinator, applied


def _reply_refused(data, user_id="admin", coordinator=None, users=None):
    hass = FakeHass(FakeAuth(users or {"admin": FakeUser(is_admin=True)}))
    orig = services._find_coordinator
    services._find_coordinator = lambda hass, device_id: coordinator
    try:
        _run(services._async_handle_reply(hass, _call(data, user_id=user_id)))
    except ServiceValidationError as err:
        return err
    finally:
        services._find_coordinator = orig
    raise AssertionError("expected ServiceValidationError")


def test_reply_needs_a_signed_in_admin():
    assert _reply_refused(_reply_data(), user_id=None).translation_key == (
        "reply_needs_user"
    )
    users = {"user": FakeUser(is_admin=False)}
    err = _reply_refused(_reply_data(), user_id="user", users=users)
    assert err.translation_key == "reply_needs_admin"


def test_reply_needs_confirm():
    err = _reply_refused(_reply_data(confirm=False))
    assert err.translation_key == "reply_needs_confirm"


def test_reply_unknown_team_is_refused():
    assert _reply_refused(_reply_data()).translation_key == "team_not_found"


def test_reply_needs_a_web_login():
    class PersonKeyApi:
        pass

    coordinator, _ = _reply_coordinator(PersonKeyApi())
    err = _reply_refused(_reply_data(), coordinator=coordinator)
    assert err.translation_key == "reply_needs_web_login"


def test_reply_unknown_activity_is_refused():
    class Api:
        async def async_reply(self, *args):
            raise AssertionError("must not be called")

    coordinator, _ = _reply_coordinator(Api())
    err = _reply_refused(_reply_data(activity_id=5), coordinator=coordinator)
    assert err.translation_key == "activity_not_found"
    assert err.translation_placeholders == {"activity_id": "5"}


def test_reply_person_not_found_lists_who_is_invited():
    web_activity = sys.modules["svenskalag.web_activity"]

    class Api:
        async def async_reply(self, *args):
            raise web_activity.ReplyPersonNotFound(["Test Barn A", "Test Barn B"])

    coordinator, _ = _reply_coordinator(Api())
    err = _reply_refused(_reply_data(), coordinator=coordinator)
    assert err.translation_key == "reply_person_not_found"
    assert err.translation_placeholders == {"names": "Test Barn A, Test Barn B"}


def test_reply_site_error_is_wrapped():
    class Api:
        async def async_reply(self, *args):
            raise services.SvenskalagError("nej")

    coordinator, _ = _reply_coordinator(Api())
    hass = FakeHass(FakeAuth({"admin": FakeUser(is_admin=True)}))
    orig = services._find_coordinator
    services._find_coordinator = lambda hass, device_id: coordinator
    try:
        _run(services._async_handle_reply(hass, _call(_reply_data(), user_id="admin")))
    except HomeAssistantError as err:
        assert not isinstance(err, ServiceValidationError)
        assert err.translation_key == "reply_failed"
    else:
        raise AssertionError("expected HomeAssistantError")
    finally:
        services._find_coordinator = orig


def test_reply_from_an_allowed_automation():
    calls: list[int] = []

    class Api:
        async def async_reply(self, activity_id, choice, person, comment):
            calls.append(activity_id)
            return []

    coordinator, applied = _reply_coordinator(Api())
    coordinator.allow_automations = True
    hass = FakeHass(FakeAuth({}))
    _with_coordinator(
        coordinator,
        lambda: _run(
            services._async_handle_reply(hass, _call(_reply_data(), user_id=None))
        ),
    )
    assert calls == [81000001]
    assert applied == [(81000001, [])]


def test_reply_saves_and_updates_the_entities():
    calls: list[tuple] = []
    replies = [{"name": "Test Barn A", "response": "yes"}]

    class Api:
        async def async_reply(self, activity_id, choice, person, comment):
            calls.append((activity_id, choice, person, comment))
            return replies

    coordinator, applied = _reply_coordinator(Api())
    hass = FakeHass(FakeAuth({"admin": FakeUser(is_admin=True)}))
    orig = services._find_coordinator
    services._find_coordinator = lambda hass, device_id: coordinator
    try:
        data = _reply_data(person="Test Barn A", comment="kommer")
        _run(services._async_handle_reply(hass, _call(data, user_id="admin")))
    finally:
        services._find_coordinator = orig
    assert calls == [(81000001, "attending", "Test Barn A", "kommer")]
    assert applied == [(81000001, replies)]


if __name__ == "__main__":
    failures = 0
    tests = [
        (n, f)
        for n, f in sorted(globals().items())
        if n.startswith("test_") and callable(f)
    ]
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as err:
            failures += 1
            print(f"FAIL {name}: {err!r}")
        except Exception as err:  # noqa: BLE001 - surface any stubbing mistakes as failures
            failures += 1
            print(f"ERROR {name}: {err!r}")
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    sys.exit(1 if failures else 0)
