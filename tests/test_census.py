"""Tests for install census client (schema v3; on by default, opt-out)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.jullix.census import (
    _bucket_site_count,
    collect_enabled_features,
    collect_presence_dims,
    sanitize_census_payload,
    site_count_across_entries,
)
from custom_components.jullix.const import (
    CENSUS_APP,
    CENSUS_SCHEMA_VERSION,
    CENSUS_URL,
    CONF_INSTALL_IDS,
    OPTION_ENABLE_CENSUS,
    OPTION_ENABLE_COST,
    OPTION_ENABLE_EVENTS,
    OPTION_ENABLE_STATISTICS,
)


def test_census_url_matches_timetracker_host():
    assert CENSUS_URL == "https://analytics.timetracker.drytrix.com"


def test_bucket_site_count():
    assert _bucket_site_count(0) == "1"
    assert _bucket_site_count(1) == "1"
    assert _bucket_site_count(3) == "2-5"
    assert _bucket_site_count(5) == "2-5"
    assert _bucket_site_count(6) == "6+"
    assert _bucket_site_count(20) == "6+"


def test_sanitize_census_payload_schema():
    raw = {
        "schema_version": 99,
        "app": "wrong",
        "install_id": "550e8400-e29b-41d4-a716-446655440000",
        "event": "heartbeat",
        "app_version": "1.12.2",
        "install_method": "source",
        "platform": "Linux",
        "architecture": "x86_64",
        "release_channel": "stable",
        "locale": "en_US",
        "secret": "drop-me",
        "dims": {
            "site_count_bucket": "1",
            "use_local": False,
            "ha_version": "2024.12",
            "features": ["statistics", "not-a-feature", "events"],
            "has_battery": True,
            "has_charger": False,
            "has_solar": True,
            "hostname": "evil.local",
        },
    }
    clean = sanitize_census_payload(raw)
    assert clean is not None
    assert clean["schema_version"] == CENSUS_SCHEMA_VERSION
    assert clean["app"] == CENSUS_APP
    assert "secret" not in clean
    assert "hostname" not in clean["dims"]
    assert clean["dims"]["features"] == ["statistics", "events"]
    assert set(clean.keys()) <= {
        "schema_version",
        "app",
        "install_id",
        "event",
        "app_version",
        "install_method",
        "platform",
        "architecture",
        "release_channel",
        "locale",
        "previous_version",
        "dims",
    }


def test_sanitize_rejects_unknown_event():
    assert sanitize_census_payload({"event": "explode", "dims": {}}) is None


def test_sanitize_previous_version_only_on_upgraded():
    base = {
        "event": "heartbeat",
        "install_id": "550e8400-e29b-41d4-a716-446655440000",
        "app_version": "1.0.0",
        "install_method": "source",
        "platform": "Linux",
        "architecture": "x86_64",
        "release_channel": "stable",
        "locale": "en_US",
        "previous_version": "0.9.0",
        "dims": {"features": []},
    }
    clean = sanitize_census_payload(base)
    assert clean is not None
    assert "previous_version" not in clean

    upgraded = dict(base)
    upgraded["event"] = "upgraded"
    clean_up = sanitize_census_payload(upgraded)
    assert clean_up is not None
    assert clean_up["previous_version"] == "0.9.0"


def test_collect_enabled_features_union():
    e1 = MagicMock()
    e1.options = {
        OPTION_ENABLE_STATISTICS: True,
        OPTION_ENABLE_EVENTS: True,
        OPTION_ENABLE_COST: False,
    }
    e2 = MagicMock()
    e2.options = {OPTION_ENABLE_COST: True, OPTION_ENABLE_STATISTICS: False}
    features = collect_enabled_features([e1, e2])
    assert "statistics" in features
    assert "events" in features
    assert "cost" in features
    # Stable allowlist order
    assert features == [f for f in (
        "cost",
        "statistics",
        "charger_control",
        "plug_control",
        "insights",
        "events",
        "adaptive_polling",
        "charger_session",
        "session_history",
    ) if f in features]


def test_site_count_across_entries():
    e1 = MagicMock()
    e1.data = {CONF_INSTALL_IDS: ["a", "b"]}
    e2 = MagicMock()
    e2.data = {CONF_INSTALL_IDS: ["b", "c"]}
    assert site_count_across_entries([e1, e2]) == 3


def test_collect_presence_dims(sample_installation_snapshot):
    hass = MagicMock()
    coordinator = MagicMock()
    coordinator.data = {"inst-1": sample_installation_snapshot}
    hass.data = {
        "jullix": {
            "entry-1": {"coordinator": coordinator},
        }
    }
    dims = collect_presence_dims(hass)
    assert dims["has_charger"] is True
    assert dims["has_solar"] is True


@pytest.mark.asyncio
async def test_post_skipped_when_opted_out():
    from custom_components.jullix.census import JullixCensusClient

    hass = MagicMock()
    hass.data = {"jullix": {"_meta": {}}}
    hass.config_entries.async_entries = MagicMock(return_value=[])
    hass.config = SimpleNamespace(language="en", version="2024.12.0", config_dir="/tmp")

    with patch("custom_components.jullix.census.Store") as mock_store_cls:
        mock_store_cls.return_value = MagicMock()
        client = JullixCensusClient(hass)
    client._data = {"install_id": "550e8400-e29b-41d4-a716-446655440000"}
    client._app_version = "1.12.2"

    with patch.object(client, "_post", new_callable=AsyncMock) as mock_post:
        await client.async_report_now()
        mock_post.assert_not_called()


@pytest.mark.asyncio
async def test_report_now_posts_when_opted_in():
    from custom_components.jullix.census import JullixCensusClient

    entry = MagicMock()
    entry.options = {OPTION_ENABLE_CENSUS: True}
    entry.data = {CONF_INSTALL_IDS: ["inst-1"]}

    hass = MagicMock()
    hass.data = {"jullix": {"_meta": {}}}
    hass.config_entries.async_entries = MagicMock(return_value=[entry])
    hass.config = SimpleNamespace(
        language="en-GB", version="2024.12.3", config_dir="/tmp"
    )

    with patch("custom_components.jullix.census.Store") as mock_store_cls:
        store = MagicMock()
        store.async_save = AsyncMock()
        mock_store_cls.return_value = store
        client = JullixCensusClient(hass)
    client._data = {"install_id": "550e8400-e29b-41d4-a716-446655440000"}
    client._app_version = "1.12.2"

    with patch.object(client, "_post", new_callable=AsyncMock) as mock_post:

        async def _post_side_effect(payload):
            assert payload["app"] == CENSUS_APP
            assert payload["schema_version"] == CENSUS_SCHEMA_VERSION
            assert payload["event"] in ("first_seen", "heartbeat", "upgraded")
            if payload["event"] == "first_seen":
                client._data["first_seen_sent_at"] = "2026-01-01T00:00:00+00:00"
            return True

        mock_post.side_effect = _post_side_effect
        await client.async_report_now()
        assert mock_post.await_count >= 1
        events = [c.args[0]["event"] for c in mock_post.await_args_list]
        assert events == ["first_seen", "heartbeat"]  # _post is faked: nothing was recorded


class _FakeStore:
    """Store that survives a new client, like the file on disk."""

    def __init__(self, data=None) -> None:
        self.data = data

    async def async_load(self):
        return dict(self.data) if self.data else None

    async def async_save(self, data) -> None:
        self.data = dict(data)


class _Census:
    """Real census code with a fake store and a fake receiver."""

    def __init__(self, monkeypatch) -> None:
        from custom_components.jullix import census

        self.module = census
        self.store = _FakeStore()
        self.events: list[str] = []
        self.entries: list = []
        self.hass = MagicMock()
        self.hass.data = {}
        self.hass.config = SimpleNamespace(language="nl", version="2026.12.1")
        self.hass.config_entries.async_entries = lambda _domain: list(self.entries)
        monkeypatch.setattr(census, "Store", lambda *_a: self.store)
        monkeypatch.setattr(census, "async_track_time_interval", lambda *_a: lambda: None)
        monkeypatch.setattr(
            census,
            "async_get_integration",
            AsyncMock(return_value=SimpleNamespace(version="1.15.0")),
        )
        monkeypatch.setattr(census, "async_get_clientsession", lambda _hass: self)

    def post(self, _url, *, json, **_kwargs):
        self.events.append(json["event"])
        response = MagicMock()
        response.__aenter__ = AsyncMock(return_value=SimpleNamespace(status=204))
        response.__aexit__ = AsyncMock(return_value=False)
        return response

    def entry(self, entry_id: str, enabled: bool):
        entry = MagicMock()
        entry.entry_id = entry_id
        entry.options = {OPTION_ENABLE_CENSUS: enabled}
        entry.data = {CONF_INSTALL_IDS: [entry_id]}
        self.entries.append(entry)
        return entry

    async def reload(self) -> None:
        """What an options change or a restart does."""
        await self.module.async_unload_census_if_last(self.hass)
        self.hass.data = {}
        await self.module.async_sync_census(self.hass)


@pytest.fixture
def census(monkeypatch):
    return _Census(monkeypatch)


@pytest.mark.asyncio
async def test_reloads_send_one_ping_a_day(census):
    census.entry("a", True)
    for _ in range(4):
        await census.reload()
    assert census.events == ["first_seen"]

    census.store.data["last_ping_at"] = "2026-01-01T00:00:00+00:00"
    await census.reload()
    assert census.events == ["first_seen", "heartbeat"]


@pytest.mark.asyncio
async def test_goodbye_once_when_turned_off(census):
    entry = census.entry("a", True)
    await census.reload()
    entry.options = {OPTION_ENABLE_CENSUS: False}
    await census.reload()
    await census.reload()
    assert census.events == ["first_seen", "goodbye"]

    entry.options = {OPTION_ENABLE_CENSUS: True}
    await census.reload()
    assert census.events[-1] == "heartbeat"


@pytest.mark.asyncio
async def test_goodbye_when_last_sharing_entry_is_removed(census):
    first, second = census.entry("a", True), census.entry("b", True)
    await census.reload()
    await census.module.async_remove_census_entry(census.hass, first)
    assert census.events == ["first_seen"]
    census.entries.remove(first)
    # Home Assistant may still list the entry it is removing.
    await census.module.async_remove_census_entry(census.hass, second)
    assert census.events == ["first_seen", "goodbye"]


@pytest.mark.asyncio
async def test_never_sends_when_sharing_was_never_on(census):
    entry = census.entry("a", False)
    await census.reload()
    await census.module.async_remove_census_entry(census.hass, entry)
    assert census.events == []


@pytest.mark.parametrize(
    ("language", "expected"),
    [("nl", "nl"), ("en-GB", "en_GB"), ("zh-Hans", "zh_Hans"), ("", "unknown")],
)
def test_locale(language, expected):
    from custom_components.jullix.census import _normalize_locale

    hass = SimpleNamespace(config=SimpleNamespace(language=language))
    assert _normalize_locale(hass) == expected


@pytest.mark.asyncio
async def test_update_turns_sharing_off_without_sending(census):
    from custom_components.jullix import async_migrate_entry

    def update(entry, **changes):
        for key, value in changes.items():
            setattr(entry, key, value)

    census.hass.config_entries.async_update_entry = update
    entries = [census.entry("a", True), census.entry("b", True)]
    for entry in entries:
        entry.version, entry.minor_version = 1, 1
    await census.reload()
    census.events.clear()
    census.hass.data = {}

    assert await async_migrate_entry(census.hass, entries[0])
    await census.reload()  # "a" is set up before "b" is migrated
    assert await async_migrate_entry(census.hass, entries[1])
    await census.reload()
    assert census.events == []
    assert [e.options[OPTION_ENABLE_CENSUS] for e in entries] == [False, False]

    entries[0].options = {OPTION_ENABLE_CENSUS: True}
    assert await async_migrate_entry(census.hass, entries[0])  # nothing left to do
    await census.reload()
    assert census.events == ["heartbeat"]
