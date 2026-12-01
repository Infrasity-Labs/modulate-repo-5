# Contributing

Thanks for helping. Small, focused changes are easiest to review.

## Setup

```bash
uv sync
uv run pytest -q
```

Python 3.11 or newer. The whole suite runs in about 8 seconds and needs no network, no Velma key and no Twilio account.

## Ground rules

- **Do not guess Velma field names, close codes or limits.** Check [docs.modulate.ai](https://docs.modulate.ai) and link the page in your change.
- **Tests never spend credits.** Use `call_router.mock_velma` and `RouterHarness` (see `tests/conftest.py`). A live check belongs in the pull request description, run with `call-router-replay <clip> --velma live`.
- **Never log the API key.** Anything that can contain a Velma URL or error text goes through `velma.scrub`.
- **Decision logic stays pure.** `policy.py` has no I/O and no clock. Add a unit test there before touching the engine.
- A new failure path needs a `FailureKind`, a default action, an `ON_<NAME>` setting, a README table row and an end-to-end test.
- Keep the dashboard a single file with no build step.

## Pull requests

Say what changed and why, and paste the output of `uv run pytest -q`. If you touched thresholds or window handling, include a live replay result.
