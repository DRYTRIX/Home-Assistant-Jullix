"""Tests for virtual charger filtering and idle energy parsing."""

from __future__ import annotations

from custom_components.jullix.models.charger import parse_chargers_list
from custom_components.jullix.models.util import normalize_charger_mac


def test_parse_chargers_skips_virtual_connection_status():
    data = [
        {
            "device_id": "f412faed7298",
            "name": "Charger online",
            "connection": {"status": "online", "error": "no_error"},
            "active": True,
        },
        {
            "device_id": "d09fd9100098",
            "name": "Charger virtual",
            "connection": {"status": "virtual", "error": "not_connected_to_router"},
            "active": False,
        },
    ]
    chargers = parse_chargers_list(data)
    assert len(chargers) == 1
    assert chargers[0].mac == "f412faed7298"


def test_parse_chargers_skips_top_level_virtual_status():
    data = [{"device_id": "abc", "status": "virtual", "name": "V"}]
    assert parse_chargers_list(data) == ()


def test_parse_chargers_unwraps_data_envelope():
    data = {"data": [{"device_id": "aabbcc", "name": "Charger"}]}
    chargers = parse_chargers_list(data)
    assert len(chargers) == 1
    assert chargers[0].mac == "aabbcc"


def test_normalize_charger_mac_strips_separators():
    assert normalize_charger_mac("D0:9F:D9:10:00:90") == "d09fd9100090"
    assert normalize_charger_mac("d09fd9100090") == "d09fd9100090"
    assert normalize_charger_mac(" AA-BB.CC ") == "aabbcc"
