"""Translation strings follow the rules hassfest checks.

Runs with pytest, or directly with: python3 tests/test_translations.py
"""

from __future__ import annotations

import json
import pathlib
import re
from collections.abc import Iterator

PKG_DIR = (
    pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "svenskalag"
)
FILES = [PKG_DIR / "strings.json", *sorted((PKG_DIR / "translations").glob("*.json"))]
URL_RE = re.compile(r"https?://|www\.|\b[\w-]+\.(?:se|com|org|net)\b", re.IGNORECASE)
PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def _strings(node: object, path: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _strings(value, f"{path}.{key}" if path else key)
    elif isinstance(node, str):
        yield path, node


def test_no_urls_in_translations():
    for file in FILES:
        for path, text in _strings(json.loads(file.read_text(encoding="utf-8"))):
            assert not URL_RE.search(text), f"{file.name}: {path}: {text}"


def test_translations_use_the_same_placeholders():
    reference = {
        path: set(PLACEHOLDER_RE.findall(text))
        for path, text in _strings(json.loads(FILES[0].read_text(encoding="utf-8")))
    }
    for file in FILES[1:]:
        for path, text in _strings(json.loads(file.read_text(encoding="utf-8"))):
            if path in reference:
                assert set(PLACEHOLDER_RE.findall(text)) == reference[path], (
                    f"{file.name}: {path}"
                )


if __name__ == "__main__":
    test_no_urls_in_translations()
    test_translations_use_the_same_placeholders()
    print("All tests passed")
