"""Tests for Jullix repairs manager."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from custom_components.jullix.repairs import (
    ISSUE_CLOUD_CHARGER_UNAVAILABLE,
    JullixRepairsManager,
)


def test_cloud_charger_unavailable_creates_and_clears_issue():
    """Repair is created when cloud chargers are missing and cleared when resolved."""
    hass = MagicMock()
    manager = JullixRepairsManager(hass, "entry-1")

    with patch("custom_components.jullix.repairs.ir") as ir:
        manager.async_update(
            install_errors={},
            use_local=True,
            local_merge_failed=False,
            cloud_charger_missing=["1376"],
        )
        ir.async_create_issue.assert_any_call(
            hass,
            "jullix",
            f"{ISSUE_CLOUD_CHARGER_UNAVAILABLE}_entry-1",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_CLOUD_CHARGER_UNAVAILABLE,
            translation_placeholders={"installations": "1376"},
        )

        manager.async_update(
            install_errors={},
            use_local=True,
            local_merge_failed=False,
            cloud_charger_missing=[],
        )
        ir.async_delete_issue.assert_any_call(
            hass, "jullix", f"{ISSUE_CLOUD_CHARGER_UNAVAILABLE}_entry-1"
        )
