"""Tests for the default team-name generator in config_flow.py.

Runs with pytest, or directly with: python3 tests/test_config_flow_naming.py
Home Assistant is stubbed, since the real package is not installed in this
test environment.
"""

from __future__ import annotations

import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG_DIR = ROOT / "custom_components" / "svenskalag"


def _install_ha_stubs() -> None:
    if "homeassistant" in sys.modules:
        return

    ha = types.ModuleType("homeassistant")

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

    core = types.ModuleType("homeassistant.core")
    core.callback = lambda func: func

    helpers = types.ModuleType("homeassistant.helpers")
    aiohttp_client = types.ModuleType("homeassistant.helpers.aiohttp_client")
    aiohttp_client.async_get_clientsession = lambda hass: None

    selector = types.ModuleType("homeassistant.helpers.selector")
    selector.SelectOptionDict = dict
    selector.SelectSelectorConfig = lambda **kwargs: kwargs
    selector.SelectSelector = lambda config: ("select", config)
    selector.SelectSelectorMode = types.SimpleNamespace(DROPDOWN="dropdown")

    util = types.ModuleType("homeassistant.util")
    dt = types.ModuleType("homeassistant.util.dt")
    dt.now = lambda: None

    sys.modules.update(
        {
            "homeassistant": ha,
            "homeassistant.config_entries": config_entries,
            "homeassistant.core": core,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.aiohttp_client": aiohttp_client,
            "homeassistant.helpers.selector": selector,
            "homeassistant.util": util,
            "homeassistant.util.dt": dt,
        }
    )

    if "aiohttp" not in sys.modules:
        aiohttp = types.ModuleType("aiohttp")
        aiohttp.ClientError = type("ClientError", (Exception,), {})
        aiohttp.ClientSession = object
        sys.modules["aiohttp"] = aiohttp

    if "voluptuous" not in sys.modules:
        vol = types.ModuleType("voluptuous")

        class Schema:
            def __init__(self, schema=None, **k):
                self.schema = schema

        vol.Schema = Schema
        vol.Required = lambda key, **k: key
        vol.Optional = lambda key, **k: key
        vol.All = lambda *a: a
        vol.Coerce = lambda typ: typ
        vol.Range = lambda **k: k
        vol.In = lambda choices: choices
        sys.modules["voluptuous"] = vol


def _load_config_flow():
    _install_ha_stubs()

    # Load the module without running the package's __init__.py (which
    # needs a fuller Home Assistant install than this test stubs).
    pkg = types.ModuleType("svenskalag")
    pkg.__path__ = [str(PKG_DIR)]
    sys.modules.setdefault("svenskalag", pkg)
    from svenskalag import config_flow

    return config_flow


cf = _load_config_flow()


def test_default_name_splits_repeated_sport_prefix() -> None:
    """The real-world slug this feature was built for."""
    assert (
        cf._default_team_name("exempelklubb-innebandy-innebandyp2015")
        == "Innebandy P2015"
    )


def test_default_name_with_different_sport_and_code() -> None:
    assert cf._default_team_name("exempelklubb-fotboll-fotbollf07") == "Fotboll F07"


def test_default_name_prefix_with_no_suffix() -> None:
    assert cf._default_team_name("club-innebandy-innebandy") == "Innebandy"


def test_default_name_falls_back_without_shared_prefix() -> None:
    assert cf._default_team_name("club-u13") == "U13"


def test_default_name_single_segment() -> None:
    assert cf._default_team_name("p2015") == "P2015"


def test_default_name_empty_string() -> None:
    assert cf._default_team_name("") == ""


def test_clean_slug_strips_whitespace_and_slashes() -> None:
    assert cf._clean_slug("  /exempelklubb-innebandy-innebandyp2015/  ") == (
        "exempelklubb-innebandy-innebandyp2015"
    )


def test_team_schema_falls_back_to_free_text_with_no_available_teams() -> None:
    assert cf._team_schema([]) is cf.STEP_TEAM_SCHEMA


def test_team_schema_builds_a_dropdown_from_available_teams() -> None:
    teams = [
        {
            "slug": "example-sk-innebandy-p2015",
            "name": "Innebandy | P2015",
            "team_id": 1003,
            "members_count": 22,
        },
        {
            "slug": "example-sk-innebandy-p2016",
            "name": "Innebandy | P2016",
            "team_id": 1004,
            "members_count": None,
        },
    ]
    schema = cf._team_schema(teams)
    kind, config = schema.schema[cf.CONF_TEAM_SLUG]
    assert kind == "select"
    labels = {option["value"]: option["label"] for option in config["options"]}
    assert labels["example-sk-innebandy-p2015"] == "Innebandy | P2015 (22 medl.)"
    # No member count on the site shouldn't invent one.
    assert labels["example-sk-innebandy-p2016"] == "Innebandy | P2016"
    # Pages missing from the list (hidden ones) can still be typed in.
    assert config["custom_value"] is True


def test_person_name_without_name_is_none():
    assert cf._person_name({"person": {}}) is None
    assert cf._person_name({"person": {"firstName": "Test", "lastName": "Person"}}) == (
        "Test Person"
    )


def test_token_entry_title_falls_back_to_brand():
    assert cf._token_entry_title("Test Person") == "Svenskalag – Test Person"
    assert cf._token_entry_title(None) == "Svenskalag"


def test_token_unique_id():
    assert cf._token_unique_id("Test Person", "slc_abc") == "test person"
    nameless = cf._token_unique_id(None, "slc_abc")
    assert nameless.startswith("token-")
    assert "slc_abc" not in nameless
    assert nameless != cf._token_unique_id(None, "slc_def")


_TESTS = [
    test_person_name_without_name_is_none,
    test_token_entry_title_falls_back_to_brand,
    test_token_unique_id,
    test_default_name_splits_repeated_sport_prefix,
    test_default_name_with_different_sport_and_code,
    test_default_name_prefix_with_no_suffix,
    test_default_name_falls_back_without_shared_prefix,
    test_default_name_single_segment,
    test_default_name_empty_string,
    test_clean_slug_strips_whitespace_and_slashes,
    test_team_schema_falls_back_to_free_text_with_no_available_teams,
    test_team_schema_builds_a_dropdown_from_available_teams,
]


def _run() -> None:
    failures = 0
    for test in _TESTS:
        try:
            test()
        except AssertionError as err:
            failures += 1
            print(f"FAIL {test.__name__}: {err}")
        else:
            print(f"PASS {test.__name__}")
    total = len(_TESTS)
    print(f"\n{total - failures}/{total} passed")
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    _run()
