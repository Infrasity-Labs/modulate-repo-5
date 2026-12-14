import pytest

from call_router.config import ConfigError, Settings
from call_router.policy import Action, FailureKind

GOOD = {"VELMA_API_KEY": "k", "TWILIO_AUTH_TOKEN": "t", "PUBLIC_BASE_URL": "https://calls.example.com/"}


def test_minimal_environment_loads_with_safe_defaults():
    s = Settings.from_env(GOOD)
    assert s.velma_max_streams == 3 and s.dry_run
    assert s.stream_url == "wss://calls.example.com/media"
    assert s.dashboard_token  # generated when unset, so the dashboard is never open


def test_public_base_url_falls_back_to_the_address_render_provides():
    env = {k: v for k, v in GOOD.items() if k != "PUBLIC_BASE_URL"}
    assert Settings.from_env({**env, "RENDER_EXTERNAL_URL": "https://router.onrender.com"}).stream_url == "wss://router.onrender.com/media"
    # An explicit setting wins, so a custom domain still works on Render.
    both = {**env, "RENDER_EXTERNAL_URL": "https://router.onrender.com", "PUBLIC_BASE_URL": "https://calls.example.com"}
    assert Settings.from_env(both).stream_url == "wss://calls.example.com/media"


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


@pytest.mark.parametrize(
    "extra",
    [
        {"VELMA_STREAM_URL": "http://platform.modulate.ai/x"},  # websockets would raise with the key in the message
        {"VELMA_STREAM_URL": "not a url"},
        {"VELMA_STREAM_URL": "wss://"},
        {"STALL_TIMEOUT_SECONDS": "0"},
        {"FINISH_TIMEOUT_SECONDS": "0"},
        {"START_TIMEOUT_SECONDS": "0"},
        {"MIN_SPEECH_SECONDS": "0"},
        {"VELMA_CONNECT_TIMEOUT_SECONDS": "0"},
        {"LOG_LEVEL": "bogus"},
        {"REVIEW_NUMBER": "4155550123"},  # no +
        {"REVIEW_NUMBER": "+0155550123"},  # country code cannot start with 0
        {"REVIEW_NUMBER": "+1 415 555 0123"},  # no spaces
        {"REVIEW_NUMBER": "tel:+14155550123"},
        {"PROTECTED_NUMBER": "sales"},
        {"PROTECTED_NUMBER": "+1415555012345678"},  # longer than 15 digits
        {"HOLD_SECONDS": "0"},
        {"HOLD_SECONDS": "14401"},
        {"DASHBOARD_TOKEN": "demo"},  # too short to guard the call log
        {"TWILIO_API_BASE": "http://api.twilio.com"},  # the auth token would travel in clear text
        {"TWILIO_API_BASE": "api.twilio.com"},
    ],
)
def test_more_bad_values_are_rejected_in_the_readable_list(extra):
    with pytest.raises(ConfigError) as err:
        Settings.from_env({**GOOD, **extra})
    assert "Traceback" not in str(err.value) and list(extra)[0] in str(err.value)


def test_valid_numbers_urls_and_levels_are_accepted():
    s = Settings.from_env(
        {**GOOD, "REVIEW_NUMBER": "+14155550123", "PROTECTED_NUMBER": "+919876543210", "LOG_LEVEL": "DEBUG",
         "VELMA_STREAM_URL": "ws://127.0.0.1:9100/x", "STALL_TIMEOUT_SECONDS": "0.5"}
    )
    assert (s.review_number, s.protected_number, s.log_level) == ("+14155550123", "+919876543210", "debug")
    assert s.velma_url == "ws://127.0.0.1:9100/x" and s.stall_timeout_s == 0.5


def test_hold_token_and_twilio_api_base_accept_valid_values():
    s = Settings.from_env(
        {**GOOD, "HOLD_SECONDS": "14400", "DASHBOARD_TOKEN": "a-sixteen-chars!", "TWILIO_API_BASE": "https://api.twilio.com/"}
    )
    assert (s.hold_seconds, s.dashboard_token, s.twilio_api_base) == (14400, "a-sixteen-chars!", "https://api.twilio.com")
    assert len(Settings.from_env({**GOOD, "DASHBOARD_TOKEN": ""}).dashboard_token) >= 16  # empty means a random one


def test_capacity_wait_may_still_be_zero():
    assert Settings.from_env({**GOOD, "CAPACITY_WAIT_SECONDS": "0"}).capacity_wait_s == 0
