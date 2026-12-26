import pytest

from saferetry import SQLiteStore


@pytest.fixture
def path(tmp_path):
    return tmp_path / "actions.db"


def test_a_saved_result_is_still_there_after_reopening_the_file(path):
    store = SQLiteStore(path)
    assert store.start("order", "A1")
    store.mark_done("order", "A1", {"id": 7})

    record = SQLiteStore(path).get("order", "A1")

    assert (record.status, record.result) == ("done", {"id": 7})


def test_an_action_can_only_start_once(path):
    store = SQLiteStore(path)

    assert store.start("order", "A1") is True
    assert store.start("order", "A1") is False
    assert store.start("order", "A2") is True
    assert store.start("email", "A1") is True


def test_get_returns_none_for_a_new_action(path):
    assert SQLiteStore(path).get("order", "A1") is None


def test_unknown_lists_only_actions_that_never_finished(path):
    store = SQLiteStore(path)
    for key in ("A1", "A2", "A3"):
        store.start("order", key)
    store.mark_done("order", "A1", None)
    store.forget("order", "A2")

    assert [(r.action, r.key) for r in store.unknown()] == [("order", "A3")]


def test_a_memory_store_is_refused():
    with pytest.raises(ValueError, match="real file"):
        SQLiteStore(":memory:")
