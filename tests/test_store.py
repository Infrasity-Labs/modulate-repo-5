import pytest

from call_router.store import CallStore, mask_number


@pytest.mark.parametrize(
    ("number", "masked"),
    [("+14155550123", "***0123"), ("(415) 555-0199", "***0199"), ("12", "***12"), ("", ""), ("anonymous", "")],
)
def test_only_the_last_four_digits_survive(number, masked):
    assert mask_number(number) == masked


def test_call_round_trips_with_json_columns_and_masked_caller():
    store = CallStore(":memory:")
    store.create("CA1", stream_sid="MZ1", caller="+14155550123")
    store.update("CA1", decision="review", segments=[[0, 4000, "synthetic"]], events=[{"at_ms": 8000}], unscreened=1)
    row = store.get("CA1")
    assert row["caller"] == "***0123" and row["decision"] == "review"
    assert row["segments"] == [[0, 4000, "synthetic"]] and row["events"] == [{"at_ms": 8000}]
    assert row["unscreened"] is True and row["status"] == "screening"
    assert store.get("missing") is None


def test_unknown_columns_are_refused_not_interpolated_into_sql():
    store = CallStore(":memory:")
    store.create("CA1")
    with pytest.raises(KeyError):
        store.update("CA1", **{"decision = 'block', status": "x"})
    assert store.get("CA1")["decision"] == "pending"


def test_recent_is_newest_first_and_counts_group_by_decision(monkeypatch):
    clock = iter(range(100, 200))
    monkeypatch.setattr("call_router.store.time.time", lambda: next(clock))
    store = CallStore(":memory:")
    for sid, decision in (("A", "allow"), ("B", "review"), ("C", "allow")):
        store.create(sid)
        store.update(sid, decision=decision)
    assert [c["call_sid"] for c in store.recent(2)] == ["C", "B"]
    assert store.counts() == {"allow": 2, "review": 1}


def test_a_file_log_uses_wal_and_survives_reopening(tmp_path):
    path = str(tmp_path / "calls.db")
    store = CallStore(path)
    assert store._db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    store.create("CA1")
    store.update("CA1", decision="block")
    store.close()
    assert CallStore(path).get("CA1")["decision"] == "block"
