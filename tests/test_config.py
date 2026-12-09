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
    [
        {"ON_VELMA_AUTH": "ignore"},
        {"ON_VELMA_AUTH": "pending"},
        {"REVIEW_SHARE": "high"},
        {"BLOCK_SHARE": "0.2"},
        {"BLOCK_MIN_CONFIDENCE": "2"},
        {"BLOCK_MIN_CONFIDENCE": "-0.5"},
        {"REVIEW_SHARE": "nan"},
        {"BLOCK_SHARE": "nan"},
        {"STALL_TIMEOUT_SECONDS": "inf"},
        {"PORT": "99999"},
        {"PORT": "0"},
        {"BLOCK_MIN_SPEECH_SECONDS": "16"},  # above review's 8 s: block could never fire
    ],
)
def test_bad_values_are_rejected(extra):
    with pytest.raises(ConfigError):
        Settings.from_env({**GOOD, **extra})


def test_default_thresholds_make_block_reachable():
    t = Settings.from_env(GOOD).thresholds
    assert t.block_min_speech_ms <= t.review_min_speech_ms and t.block_share <= 1


def test_block_can_be_turned_off_and_then_may_ask_for_more_speech():
    t = Settings.from_env({**GOOD, "BLOCK_SHARE": "1.01", "BLOCK_MIN_SPEECH_SECONDS": "16"}).thresholds
    assert t.block_share == 1.01


def test_start_timeout_is_configurable():
    assert Settings.from_env({**GOOD, "START_TIMEOUT_SECONDS": "3"}).start_timeout_s == 3.0
