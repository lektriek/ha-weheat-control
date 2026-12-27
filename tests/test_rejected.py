"""A submission refused by the server is a definite outcome and must not block writes."""

import time
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import ClientSession
from homeassistant.exceptions import HomeAssistantError
from test_weheat import config_entry

from custom_components.weheat_control.api import Installation, WeheatApi, WeheatError
from custom_components.weheat_control.coordinator import WeheatCoordinator
from custom_components.weheat_control.sensor import RequestSensor

pytest_plugins = ["test_weheat"]


@pytest.mark.parametrize("status,blocked", [(400, False), (422, False), (409, True), (500, True)])
async def test_only_a_definite_rejection_keeps_writes_open(hass, status, blocked):
    async with ClientSession() as session:
        api = WeheatApi(session)
        coordinator = WeheatCoordinator(hass, config_entry(), api)
        boost = {"DhwBoostEndTime": str(int(time.time()) + 1800)}
        error = WeheatError("refused", code="http_error", http_status=status)
        with (
            patch.object(api, "settings", new_callable=AsyncMock, return_value={"dhwAvailable": 1}),
            patch.object(
                api, "installations", new_callable=AsyncMock, return_value=[Installation("installation-1", "board-1")]
            ),
            patch.object(api, "patch", new_callable=AsyncMock, side_effect=error) as submit,
        ):
            with pytest.raises(HomeAssistantError, match="uncertain" if blocked else f"rejected.*{status}"):
                await coordinator.async_write(boost)
            restored = WeheatCoordinator(hass, coordinator.entry, api)
            await restored.async_load_operation()
            for current in (coordinator, restored):
                assert current.operation["terminal"] is not blocked
                sensor = RequestSensor(current)
                assert sensor.native_value == ("submission_uncertain" if blocked else "rejected")
                assert sensor.native_value in sensor.options
            with pytest.raises(HomeAssistantError, match="unresolved" if blocked else "rejected"):
                await restored.async_write(boost)
            assert submit.await_count == (1 if blocked else 2)


@pytest.mark.parametrize(
    "change,released",
    [
        ({}, True),
        ({"http_status": 500}, False),
        ({"error_code": "timeout", "http_status": None}, False),
        ({"request_id": "request-1"}, False),
    ],
)
async def test_rejection_recorded_as_uncertain_by_older_versions_is_released(hass, change, released):
    async with ClientSession() as session:
        coordinator = WeheatCoordinator(hass, config_entry(), WeheatApi(session))
        coordinator.operation = {
            "state": "submission_uncertain",
            "terminal": False,
            "board_id": "board-1",
            "settings": {"DhwScheduleSafetyTemperature": 10},
            "created_at": int(time.time()),
            "history": [],
            "error_code": "http_error",
            "http_status": 400,
            **change,
        }
        await coordinator._save_operation()
        restored = WeheatCoordinator(hass, coordinator.entry, coordinator.api)
        await restored.async_load_operation()
        assert restored.operation["terminal"] is released
        assert restored.operation["state"] == ("rejected" if released else "submission_uncertain")
