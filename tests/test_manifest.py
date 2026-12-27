"""Checks hassfest and HACS would otherwise only catch in CI.

Runs with pytest, or directly with: python3 tests/test_manifest.py
"""

from __future__ import annotations

import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "custom_components" / "svenskalag" / "manifest.json"


def _manifest() -> dict[str, object]:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_manifest_keys_sorted_like_hassfest() -> None:
    keys = list(_manifest())
    assert keys[:2] == ["domain", "name"]
    assert keys[2:] == sorted(keys[2:])


def test_manifest_version_is_major_minor_patch() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", str(_manifest()["version"]))


def test_changelog_has_section_for_manifest_version() -> None:
    version = re.escape(str(_manifest()["version"]))
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## \[?v?{version}\]?", changelog, re.MULTILINE)


if __name__ == "__main__":
    for test in (
        test_manifest_keys_sorted_like_hassfest,
        test_manifest_version_is_major_minor_patch,
        test_changelog_has_section_for_manifest_version,
    ):
        test()
        print(f"PASS {test.__name__}")
