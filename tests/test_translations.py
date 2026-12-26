"""Every translation must cover strings.json, with the same placeholders."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent / "custom_components" / "jullix"


def _flatten(node, path=""):
    if isinstance(node, dict):
        return {k: v for key, val in node.items() for k, v in _flatten(val, f"{path}.{key}").items()}
    return {path: node}


@pytest.mark.parametrize("language", ["en", "nl", "fr"])
def test_translation_is_complete(language):
    source = _flatten(json.loads((ROOT / "strings.json").read_text("utf-8")))
    target = _flatten(json.loads((ROOT / "translations" / f"{language}.json").read_text("utf-8")))
    assert target.keys() == source.keys()
    for key, text in source.items():
        assert target[key].strip(), key
        assert sorted(re.findall(r"{\w+}", target[key])) == sorted(re.findall(r"{\w+}", text)), key
    if language == "en":
        assert target == source


def test_translation_keys_in_code_exist():
    """An entity whose key is missing would end up without a name."""
    entity = json.loads((ROOT / "strings.json").read_text("utf-8"))["entity"]
    known = {key for platform in entity.values() for key in platform}
    used = set()
    for path in ROOT.rglob("*.py"):
        used.update(re.findall(r'translation_key="(\w+)"', path.read_text("utf-8")))
    assert used and used <= known
