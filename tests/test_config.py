import pytest

from call_router.config import ConfigError, Settings
from call_router.policy import Action, FailureKind

GOOD = {"VELMA_API_KEY": "k", "TWILIO_AUTH_TOKEN": "t", "PUBLIC_BASE_URL": "https://calls.example.com/"}


def test_minimal_environment_loads_with_safe_defaults():
    s = Settings.from_env(GOOD)
    assert s.velma_max_streams == 3 and s.dry_run
    assert s.stream_url == "wss://calls.example.com/media"
    assert s.dashboard_token  # generated when unset, so the dashboard is never open


def test_every_missing_required_value_is_reported_at_once():
    with pytest.raises(ConfigError) as err:
        Settings.from_env({})
    text = str(err.value)
    assert "VELMA_API_KEY" in text and "TWILIO_AUTH_TOKEN" in text and "PUBLIC_BASE_URL" in text


def test_failure_actions_and_thresholds_come_from_the_environment():
    s = Settings.from_env({**GOOD, "ON_VELMA_CAPACITY": "review", "REVIEW_SHARE": "0.6", "REVIEW_MIN_SPEECH_SECONDS": "10"})
    assert s.failure_actions[FailureKind.VELMA_CAPACITY] is Action.REVIEW
    assert s.thresholds.review_share == 0.6 and s.thresholds.review_min_speech_ms == 10_000


@pytest.mark.parametrize(
    "extra",
    [{"ON_VELMA_AUTH": "ignore"}, {"ON_VELMA_AUTH": "pending"}, {"REVIEW_SHARE": "high"}, {"BLOCK_SHARE": "0.2"}],
)
def test_bad_values_are_rejected(extra):
    with pytest.raises(ConfigError):
        Settings.from_env({**GOOD, **extra})
