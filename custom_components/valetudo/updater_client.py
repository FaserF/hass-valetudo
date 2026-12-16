"""REST API state-machine client for Valetudo OTA firmware updates."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .device_utils import _resolve_network_identity

_LOGGER = logging.getLogger(__name__)

# Valetudo updater state class names
S_IDLE = "ValetudoUpdaterIdleState"
S_ERROR = "ValetudoUpdaterErrorState"
S_AVAILABLE = "ValetudoUpdaterUpdateAvailableState"
S_DOWNLOADING = "ValetudoUpdaterDownloadingState"
S_DOWNLOADED = "ValetudoUpdaterDownloadedState"
S_APPROVAL_PENDING = "ValetudoUpdaterApprovalPendingState"
S_APPLY_PENDING = "ValetudoUpdaterApplyPendingState"
S_FINALIZATION_PENDING = "ValetudoUpdaterFinalizationPendingState"
S_APPLYING = "ValetudoUpdaterApplyingState"

POLL_INTERVAL = 3
TIMEOUT_CHECK = 45
TIMEOUT_DOWNLOAD = 1800
TIMEOUT_APPLY = 30


async def async_run_valetudo_update(
    hass: HomeAssistant,
    device: dr.DeviceEntry,
    version: str | None,
    on_progress: Callable[[int], None],
    on_in_progress: Callable[[bool], None],
) -> None:
    """Trigger firmware update via Valetudo REST API.

    State flow:
      idle/error -> [check] -> update_available -> [download] -> downloaded -> [apply] -> (reboot)
    """
    ip, _ = await _resolve_network_identity(hass, device.id)
    if not ip:
        msg = (
            f"Valetudo: Cannot trigger update for {device.name}: No IP or hostname found. "
            "Make sure the Wi-Fi sensor or configuration URL is available."
        )
        _LOGGER.error(msg)
        raise HomeAssistantError(msg)

    base_url = f"http://{ip}/api/v2/updater"
    session = async_get_clientsession(hass)

    async def _get_state() -> dict[str, Any] | None:
        try:
            async with session.get(
                f"{base_url}/state",
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status == 200:
                    return await resp.json(content_type=None)
                body = await resp.text()
                _LOGGER.error(
                    "Valetudo: Could not read updater state for %s: HTTP %s - %s",
                    device.name,
                    resp.status,
                    body,
                )
        except TimeoutError:
            _LOGGER.warning(
                "Valetudo: Timeout reading updater state for %s", device.name
            )
        except aiohttp.ClientError as err:
            _LOGGER.error("Valetudo: Network error reading updater state: %s", err)
        except Exception:
            _LOGGER.exception("Valetudo: Unexpected error reading updater state")
        return None

    async def _put_action(action: str, req_timeout: int = 30) -> bool:
        try:
            async with session.put(
                base_url,
                json={"action": action},
                headers={"Content-Type": "application/json"},
                timeout=aiohttp.ClientTimeout(total=req_timeout),
            ) as resp:
                if resp.status in (200, 202):
                    _LOGGER.info(
                        "Valetudo: updater action '%s' accepted for %s (HTTP %s)",
                        action,
                        device.name,
                        resp.status,
                    )
                    return True
                body = await resp.text()
                _LOGGER.error(
                    "Valetudo: updater action '%s' failed for %s: HTTP %s - %s",
                    action,
                    device.name,
                    resp.status,
                    body,
                )
                return False
        except TimeoutError:
            _LOGGER.error(
                "Valetudo: Timeout sending action '%s' for %s", action, device.name
            )
        except aiohttp.ClientError as err:
            _LOGGER.error(
                "Valetudo: Network error sending action '%s': %s", action, err
            )
        except Exception:
            _LOGGER.exception("Valetudo: Unexpected error sending action '%s'", action)
        return False

    async def _poll_until(
        target_states: set[str],
        timeout: int,
        pct_start: int,
        pct_end: int,
    ) -> dict[str, Any] | None:
        loop = asyncio.get_event_loop()
        deadline = loop.time() + timeout
        max_steps = max(timeout // POLL_INTERVAL, 1)
        step = 0
        consecutive_errors = 0

        while True:
            data = await _get_state()
            if data is None:
                consecutive_errors += 1
                if consecutive_errors >= 5:
                    _LOGGER.error(
                        "Valetudo: Too many consecutive network errors waiting for %s",
                        target_states,
                    )
                    return None
                await asyncio.sleep(POLL_INTERVAL)
                if loop.time() > deadline:
                    _LOGGER.error(
                        "Valetudo: Timed out (%ss) waiting for %s (network errors)",
                        timeout,
                        target_states,
                    )
                    return None
                continue

            consecutive_errors = 0
            cls = data.get("__class", "")
            busy = data.get("busy", False)
            meta = data.get("metaData") or {}
            real_progress = meta.get("progress")
            if isinstance(real_progress, (int, float)):
                pct = int(pct_start + (real_progress / 100.0) * (pct_end - pct_start))
                deadline = loop.time() + timeout
            else:
                fraction = min(step / max_steps, 1.0)
                pct = int(pct_start + fraction * (pct_end - pct_start))

            on_progress(pct)
            _LOGGER.debug(
                "Valetudo: state=%s busy=%s pct=%s%% (robot_progress=%s)",
                cls,
                busy,
                pct,
                real_progress,
            )

            if cls in target_states and not busy:
                return data
            if cls == S_ERROR and not busy:
                _LOGGER.error(
                    "Valetudo: updater entered error state for %s: %s",
                    device.name,
                    data.get("message", "unknown error"),
                )
                return data
            if loop.time() > deadline:
                _LOGGER.error(
                    "Valetudo: Timed out after %ss waiting for %s (current: %s busy=%s)",
                    timeout,
                    target_states,
                    cls,
                    busy,
                )
                return None

            step += 1
            await asyncio.sleep(POLL_INTERVAL)

    initial = await _get_state()
    if initial is None:
        msg = f"Valetudo: Cannot read updater state for {device.name} (http://{ip}/api/v2/updater/state)"
        _LOGGER.error(msg)
        raise HomeAssistantError(msg)

    cls = initial.get("__class", "")
    busy = initial.get("busy", False)
    _LOGGER.info(
        "Valetudo: Starting update for %s (target: %s) - state: %s busy: %s",
        device.name,
        version or "latest",
        cls,
        busy,
    )

    on_in_progress(True)
    on_progress(0)

    try:
        if busy:
            _LOGGER.info("Valetudo: Updater is busy (%s) - waiting to settle...", cls)
            settled = await _poll_until(
                {S_IDLE, S_ERROR, S_AVAILABLE, S_DOWNLOADED, S_DOWNLOADING},
                timeout=TIMEOUT_DOWNLOAD,
                pct_start=0,
                pct_end=5,
            )
            if settled is None:
                raise HomeAssistantError(
                    f"Valetudo: Timed out waiting for updater to settle for {device.name}"
                )
            cls = settled.get("__class", cls)

        if cls in (S_IDLE, S_ERROR):
            _LOGGER.info("Valetudo: Sending 'check' for %s...", device.name)
            if not await _put_action("check", req_timeout=15):
                raise HomeAssistantError(
                    f"Valetudo: Failed to send 'check' action to {device.name}"
                )
            settled = await _poll_until(
                {S_AVAILABLE, S_APPROVAL_PENDING, S_IDLE},
                timeout=TIMEOUT_CHECK,
                pct_start=5,
                pct_end=15,
            )
            if settled is None:
                raise HomeAssistantError(
                    f"Valetudo: Update check timed out for {device.name}"
                )
            cls = settled.get("__class", cls)
            if cls == S_ERROR:
                raise HomeAssistantError(
                    f"Valetudo: Updater error during check for {device.name}: {settled.get('message', 'unknown error')}"
                )
            if cls not in (S_AVAILABLE, S_APPROVAL_PENDING):
                _LOGGER.warning(
                    "Valetudo: No update available after check for %s (state: %s).",
                    device.name,
                    cls,
                )
                return

        on_progress(15)

        if cls in (S_AVAILABLE, S_APPROVAL_PENDING):
            _LOGGER.info(
                "Valetudo: Update available/pending (%s) - sending 'download' for %s...",
                cls,
                device.name,
            )
            if not await _put_action("download", req_timeout=15):
                raise HomeAssistantError(
                    f"Valetudo: Failed to start firmware download for {device.name}"
                )
            settled = await _poll_until(
                {S_APPLY_PENDING, S_FINALIZATION_PENDING, S_DOWNLOADED},
                timeout=TIMEOUT_DOWNLOAD,
                pct_start=20,
                pct_end=85,
            )
            if settled is None:
                raise HomeAssistantError(
                    f"Valetudo: Firmware download timed out for {device.name}"
                )
            if settled.get("__class", cls) == S_ERROR:
                raise HomeAssistantError(
                    f"Valetudo: Firmware download failed for {device.name}: {settled.get('message', 'unknown error')}"
                )
            cls = settled.get("__class", cls)
        elif cls == S_DOWNLOADING:
            _LOGGER.info(
                "Valetudo: Download in progress for %s - waiting for completion...",
                device.name,
            )
            settled = await _poll_until(
                {S_APPLY_PENDING, S_FINALIZATION_PENDING, S_DOWNLOADED},
                timeout=TIMEOUT_DOWNLOAD,
                pct_start=20,
                pct_end=85,
            )
            if settled is None:
                raise HomeAssistantError(
                    f"Valetudo: Firmware download timed out for {device.name}"
                )
            if settled.get("__class", cls) == S_ERROR:
                raise HomeAssistantError(
                    f"Valetudo: Firmware download failed for {device.name}: {settled.get('message', 'unknown error')}"
                )
            cls = settled.get("__class", cls)

        on_progress(85)

        if cls in (
            S_APPLY_PENDING,
            S_FINALIZATION_PENDING,
            S_DOWNLOADED,
            S_APPLYING,
        ):
            if cls == S_APPLYING:
                on_progress(100)
                _LOGGER.info(
                    "Valetudo: %s is already applying the update.", device.name
                )
                return

            _LOGGER.info(
                "Valetudo: Sending 'apply' for %s (current state: %s)...",
                device.name,
                cls,
            )
            if not await _put_action("apply", req_timeout=TIMEOUT_APPLY):
                raise HomeAssistantError(
                    f"Valetudo: 'apply' action was rejected for {device.name}"
                )

            on_progress(100)
            _LOGGER.info(
                "Valetudo: 'apply' accepted for %s - robot is rebooting into new firmware.",
                device.name,
            )
        else:
            raise HomeAssistantError(
                f"Valetudo: Cannot send 'apply' for {device.name} while in state '{cls}'."
            )
    finally:
        on_in_progress(False)
