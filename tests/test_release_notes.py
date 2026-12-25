"""The release notes come from the right CHANGELOG section.

Runs with pytest, or directly with: python3 tests/test_release_notes.py
"""

from __future__ import annotations

import importlib.util
import pathlib

_PATH = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "release_notes.py"
_SPEC = importlib.util.spec_from_file_location("release_notes", _PATH)
assert _SPEC and _SPEC.loader
rn = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rn)

CHANGELOG = """# Ändringslogg

## [Unreleased]
- Något på gång

## [0.3.8] - 2026-12-24
### Nytt
- Tjänsten svenskalag.reply

### Rättat
- Platshållare räknas som inställda

## v0.3.7 (2026-12-22)
- web_client uppdelad

## 0.3.6
- Kalenderfix
"""


def test_section_with_brackets_and_date_keeps_subheadings():
    body = rn.section(CHANGELOG, "0.3.8")
    assert body is not None
    assert body.startswith("### Nytt")
    assert "Platshållare räknas som inställda" in body
    assert "web_client" not in body


def test_tag_prefix_and_other_heading_styles():
    assert rn.section(CHANGELOG, "v0.3.7") == "- web_client uppdelad"
    assert rn.section(CHANGELOG, "0.3.6") == "- Kalenderfix"


def test_missing_or_partial_version_is_not_found():
    assert rn.section(CHANGELOG, "0.3.9") is None
    # 0.3.1 must not match 0.3.10 or similar.
    assert rn.section("## 0.3.10\n- x\n", "0.3.1") is None


def test_empty_section_is_not_found():
    assert rn.section("## 0.4.0\n\n## 0.3.9\n- x\n", "0.4.0") is None


def test_main_exit_codes():
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        path = pathlib.Path(folder) / "CHANGELOG.md"
        assert rn.main(["x", "0.3.8", str(path)]) == 1
        path.write_text(CHANGELOG, encoding="utf-8")
        assert rn.main(["x", "0.3.8", str(path)]) == 0
        assert rn.main(["x", "9.9.9", str(path)]) == 1


_TESTS = [
    test_section_with_brackets_and_date_keeps_subheadings,
    test_tag_prefix_and_other_heading_styles,
    test_missing_or_partial_version_is_not_found,
    test_empty_section_is_not_found,
    test_main_exit_codes,
]

if __name__ == "__main__":
    for test in _TESTS:
        test()
        print(f"PASS {test.__name__}")
    print("All tests passed")
