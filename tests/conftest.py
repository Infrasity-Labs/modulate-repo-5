import contextlib
import dataclasses

import pytest

from call_router.config import Settings
from call_router.mock_velma import MockVelma
from call_router.replay import RouterHarness, run_call

SILENT_MULAW = b"\xff" * 8000  # one second of mu-law silence. The mock ignores content.


def audio(seconds: float) -> bytes:
    return SILENT_MULAW * int(seconds) + SILENT_MULAW[: int(8000 * (seconds % 1))]


def make_settings(**overrides) -> Settings:
    base = Settings(
        velma_api_key="unused",
        db_path=":memory:",
        finish_timeout_s=5.0,
        stall_timeout_s=20.0,
        capacity_wait_s=0.2,
        dashboard_token="test-dashboard-token",
    )
    return dataclasses.replace(base, **overrides)


class Rig:
    def __init__(self, harness: RouterHarness, mock: MockVelma):
        self.harness = harness
        self.mock = mock
        self._n = 0

    async def play(self, seconds: float = 12, *, speed: float = 0, sid: str | None = None) -> dict:
        self._n += 1
        sid = sid or f"CA{self._n:032x}"
        return await run_call(
            self.harness.app,
            self.harness.settings,
            audio(seconds),
            call_sid=sid,
            base_url=self.harness.base_url,
            speed=speed,
        )

    @property
    def applied(self):
        return self.harness.applied


@contextlib.asynccontextmanager
async def _rig(scenario: str, *, hop_ms=None, api_key=None, mock_args=None, **settings):
    mock = MockVelma(scenario=scenario, hop_ms=hop_ms, **(mock_args or {}))
    async with RouterHarness(make_settings(**settings), mock, api_key=api_key) as harness:
        yield Rig(harness, mock)


@pytest.fixture
def rig():
    return _rig
