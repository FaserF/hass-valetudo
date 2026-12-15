"""Tests for Valetudo firmware update entity and release notes rendering."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from homeassistant.components.update import UpdateEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.valetudo.const import DOMAIN
from custom_components.valetudo.update import ValetudoUpdateEntity


class _MockResponse:
    def __init__(self, status: int, payload: dict) -> None:
        self.status = status
        self._payload = payload

    async def json(self) -> dict:
        return self._payload

    async def __aenter__(self) -> _MockResponse:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


@pytest.mark.asyncio
async def test_update_entity_release_notes_and_features(hass: HomeAssistant) -> None:
    """Ensure ValetudoUpdateEntity exposes RELEASE_NOTES and returns GitHub changelog."""
    entry = MockConfigEntry(domain=DOMAIN, data={"entry_type": "augmentations"})
    entry.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "robot_test")},
        manufacturer="Valetudo",
        name="James",
        sw_version="2026.10.0",
    )

    entity = ValetudoUpdateEntity(hass, device)
    assert entity.name == "Valetudo Firmware"
    assert entity.title == "Valetudo"
    assert entity.supported_features & UpdateEntityFeature.INSTALL
    assert entity.supported_features & UpdateEntityFeature.PROGRESS
    assert entity.supported_features & UpdateEntityFeature.RELEASE_NOTES

    release_body = "## 2026.12.0\n\n- Added new map features\n- Fixed updater bug"
    mock_session = MagicMock()
    mock_session.get = MagicMock(
        return_value=_MockResponse(
            200,
            {
                "tag_name": "2026.12.0",
                "html_url": "https://github.com/Hypfer/Valetudo/releases/tag/2026.12.0",
                "body": release_body,
            },
        )
    )

    with (
        patch(
            "custom_components.valetudo.update.async_get_clientsession",
            return_value=mock_session,
        ),
        patch.object(entity, "async_write_ha_state"),
    ):
        notes = await entity.async_release_notes()

    assert notes == release_body
    assert entity.latest_version == "2026.12.0"
    assert (
        entity.release_url
        == "https://github.com/Hypfer/Valetudo/releases/tag/2026.12.0"
    )
    assert entity.release_summary == "## 2026.12.0"
