"""Shared Home Assistant / aiohttp / voluptuous stubs for the whole test suite.

pytest loads this before collecting any test_*.py file, so the stub set below
is installed exactly once per pytest run, covering the union of everything
every test file needs. This matters because several test files each install
their own partial stub set, guarded by "if X already in sys.modules: skip".
Run them with separate `python3 -I tests/test_X.py` processes (as this repo's
own CHECKLIST does) and each file's own guard is harmless, since every run
starts with an empty sys.modules. Run them together under one pytest process
instead, and whichever file's partial stubs land first in sys.modules makes
every later file's own stub-install silently skip, leaving it missing pieces
it needs. Installing the full union once, here, before any test file's own
(now-redundant, but harmless) guard runs, avoids that.

If the real `homeassistant` package is ever added as a test dependency, this
module steps aside and lets pytest use it instead.
"""

from __future__ import annotations

import sys
import types
from dataclasses import dataclass
from datetime import UTC, datetime


def _install_shared_stubs() -> None:
    try:
        import homeassistant.config_entries  # noqa: F401

        return  # The real package is installed; use it instead of stubs.
    except ImportError:
        pass

    # --- homeassistant.config_entries ---------------------------------------
    config_entries = types.ModuleType("homeassistant.config_entries")

    class ConfigEntry:
        pass

    class ConfigFlow:
        def __init_subclass__(cls, **kwargs: object) -> None:
            super().__init_subclass__()

    class ConfigFlowResult(dict):
        pass

    class ConfigSubentryFlow:
        pass

    class OptionsFlow:
        pass

    class SubentryFlowResult(dict):
        pass

    config_entries.ConfigEntry = ConfigEntry
    config_entries.ConfigFlow = ConfigFlow
    config_entries.ConfigFlowResult = ConfigFlowResult
    config_entries.ConfigSubentryFlow = ConfigSubentryFlow
    config_entries.OptionsFlow = OptionsFlow

    class ConfigEntryState:
        LOADED = "loaded"

    config_entries.ConfigEntryState = ConfigEntryState
    config_entries.SubentryFlowResult = SubentryFlowResult

    # --- homeassistant.const -------------------------------------------------
    const = types.ModuleType("homeassistant.const")

    class Platform:
        SENSOR = "sensor"
        BINARY_SENSOR = "binary_sensor"
        BUTTON = "button"
        CALENDAR = "calendar"

    const.Platform = Platform

    # --- homeassistant.core ---------------------------------------------------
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

    # --- homeassistant.exceptions ---------------------------------------------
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

    # --- homeassistant.helpers.* -----------------------------------------------
    helpers = types.ModuleType("homeassistant.helpers")

    cv = types.ModuleType("homeassistant.helpers.config_validation")
    cv.string = str
    cv.boolean = bool
    cv.config_entry_only_config_schema = lambda domain: dict

    class DeviceEntryType:
        SERVICE = "service"

    class DeviceInfo(dict):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)

    dr_mod = types.ModuleType("homeassistant.helpers.device_registry")
    dr_mod.async_get = lambda hass: None
    dr_mod.DeviceEntryType = DeviceEntryType
    dr_mod.DeviceInfo = DeviceInfo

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
    issue_registry.async_delete_issue = lambda *a, **k: None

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

    class CoordinatorEntity:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, coordinator):
            self.coordinator = coordinator

    update_coordinator.UpdateFailed = UpdateFailed
    update_coordinator.DataUpdateCoordinator = DataUpdateCoordinator
    update_coordinator.CoordinatorEntity = CoordinatorEntity

    entity_mod = types.ModuleType("homeassistant.helpers.entity")

    @dataclass(frozen=True, kw_only=True)
    class EntityDescription:
        # Like the real class: a frozen dataclass that subclasses can extend.
        key: str
        translation_key: str | None = None
        device_class: str | None = None
        entity_registry_enabled_default: bool = True

    entity_mod.EntityDescription = EntityDescription

    storage = types.ModuleType("homeassistant.helpers.storage")

    class Store:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, hass, version, key):
            self.key = key

    storage.Store = Store
    helpers.storage = storage

    entity_registry = types.ModuleType("homeassistant.helpers.entity_registry")
    entity_registry.async_get = lambda hass: None
    helpers.entity_registry = entity_registry

    selector = types.ModuleType("homeassistant.helpers.selector")
    selector.SelectOptionDict = dict
    selector.SelectSelectorConfig = lambda **kwargs: kwargs
    selector.SelectSelector = lambda config: ("select", config)
    selector.SelectSelectorMode = types.SimpleNamespace(DROPDOWN="dropdown")

    entity_platform = types.ModuleType("homeassistant.helpers.entity_platform")
    entity_platform.AddEntitiesCallback = object

    # --- homeassistant.util.dt --------------------------------------------------
    util = types.ModuleType("homeassistant.util")
    dt = types.ModuleType("homeassistant.util.dt")
    dt.now = lambda: datetime.now(UTC)
    dt.as_local = lambda value: value
    dt.get_default_time_zone = lambda: UTC
    dt.parse_datetime = lambda value: None
    util.dt = dt

    # --- homeassistant.components.* ---------------------------------------------
    components = types.ModuleType("homeassistant.components")

    calendar_component = types.ModuleType("homeassistant.components.calendar")

    class CalendarEntity:
        pass

    class CalendarEvent:
        def __init__(self, *, summary, start, end, location=None, description=None):
            self.summary = summary
            self.start = start
            self.end = end
            self.location = location
            self.description = description

    calendar_component.CalendarEntity = CalendarEntity
    calendar_component.CalendarEvent = CalendarEvent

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

    ha = types.ModuleType("homeassistant")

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
            "homeassistant.helpers.entity": entity_mod,
            "homeassistant.helpers.entity_platform": entity_platform,
            "homeassistant.helpers.selector": selector,
            "homeassistant.helpers.entity_registry": entity_registry,
            "homeassistant.helpers.storage": storage,
            "homeassistant.util": util,
            "homeassistant.util.dt": dt,
            "homeassistant.components": components,
            "homeassistant.components.calendar": calendar_component,
            "homeassistant.components.recorder": recorder,
            "homeassistant.components.recorder.models": recorder_models,
            "homeassistant.components.recorder.statistics": recorder_statistics,
        }
    )

    # --- aiohttp -----------------------------------------------------------------
    if "aiohttp" not in sys.modules:
        aiohttp = types.ModuleType("aiohttp")
        aiohttp.ClientError = type("ClientError", (Exception,), {})
        aiohttp.ClientResponseError = type(
            "ClientResponseError", (aiohttp.ClientError,), {}
        )
        aiohttp.ClientSession = object
        aiohttp.ClientTimeout = lambda **k: None
        aiohttp.CookieJar = object
        sys.modules["aiohttp"] = aiohttp

    # --- voluptuous ----------------------------------------------------------------
    if "voluptuous" not in sys.modules:
        vol = types.ModuleType("voluptuous")

        class Schema:
            def __init__(self, schema=None, **k):
                self.schema = schema

        vol.Schema = Schema
        vol.Required = lambda key, **k: key
        vol.Optional = lambda key, **k: key
        vol.In = lambda choices: choices
        vol.All = lambda *a: a
        vol.Coerce = lambda typ: typ
        vol.Range = lambda **k: k
        vol.Length = lambda **k: k
        vol.Boolean = lambda: None
        sys.modules["voluptuous"] = vol


_install_shared_stubs()
