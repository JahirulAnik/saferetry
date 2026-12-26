"""Cases from the discussion in https://github.com/langchain-ai/langgraph/issues/9622"""

import asyncio
import pickle
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from saferetry import NOT_FOUND, KeyConflict, SQLiteStore, UnknownOutcome, once


class LostReply(Exception):
    """The order was sent, but the reply never came."""


@pytest.fixture
def path(tmp_path):
    return tmp_path / "actions.db"


@pytest.fixture
def store(path):
    return SQLiteStore(path)


@pytest.fixture(params=["normal", "async"])
def call_once(request, store):
    """Wrap a normal function with @once, and call it as a normal or an async function."""

    def wrap(function, **options):
        options.setdefault("name", "order")
        if request.param == "normal":
            return once(store, **options)(function)

        async def async_function(order_id, quantity=1):
            return function(order_id, quantity)

        wrapped = once(store, **options)(async_function)
        return lambda *args, **kwargs: asyncio.run(wrapped(*args, **kwargs))

    return wrap


def by_order(order_id, quantity=1):
    return order_id


def raise_connection_error(*args):
    raise ConnectionError("the shop is offline")


@pytest.mark.parametrize(
    ("check", "reason"),
    [
        (None, "no_check"),
        (lambda *args: NOT_FOUND, "check_found_nothing"),
        (raise_connection_error, "check_failed"),
    ],
)
def test_the_error_says_why_the_result_is_unknown(call_once, check, reason):
    orders = []

    def create_order(order_id, quantity=1):
        orders.append(order_id)
        raise LostReply

    guarded = call_once(create_order, key=by_order, check=check)
    with pytest.raises(LostReply):
        guarded("A1")
    with pytest.raises(UnknownOutcome) as caught:
        guarded("A1")

    assert caught.value.reason == reason
    assert isinstance(caught.value.__cause__, ConnectionError) == (reason == "check_failed")
    assert orders == ["A1"]


def test_the_same_key_with_other_arguments_is_a_conflict(call_once):
    orders = []

    def create_order(order_id, quantity=1):
        orders.append((order_id, quantity))
        return "created"

    guarded = call_once(create_order, key=by_order)

    assert guarded("A1", 1) == "created"
    with pytest.raises(KeyConflict):
        guarded("A1", 5)
    assert guarded("A2", 5) == "created"
    assert orders == [("A1", 1), ("A2", 5)]


def test_a_conflict_is_found_before_the_check_runs(call_once):
    checks = []

    def create_order(order_id, quantity=1):
        raise LostReply

    guarded = call_once(create_order, key=by_order, check=lambda *args: checks.append(args))
    with pytest.raises(LostReply):
        guarded("A1", 1)
    with pytest.raises(KeyConflict):
        guarded("A1", 5)
    assert checks == []


def test_the_same_call_written_in_another_way_is_a_retry(call_once):
    orders = []

    def create_order(order_id, quantity=1):
        orders.append(order_id)
        return "created"

    guarded = call_once(create_order, key=by_order)

    assert guarded("A1") == "created"
    assert guarded("A1", 1) == "created"
    assert guarded(quantity=1, order_id="A1") == "created"
    assert orders == ["A1"]


def test_objects_that_are_not_json_do_not_cause_a_false_conflict(store):
    orders = []

    @once(store, key=lambda client, details: details["id"])
    def create_order(client, details):
        orders.append(details)
        return "created"

    assert create_order(object(), {"id": "A1", "size": 2}) == "created"
    assert create_order(object(), {"size": 2, "id": "A1"}) == "created"
    with pytest.raises(KeyConflict):
        create_order(object(), {"id": "A1", "size": 3})
    assert len(orders) == 1


def test_the_arguments_are_not_saved_as_text(store, path):
    @once(store, key=lambda order_id, email: order_id)
    def send_receipt(order_id, email):
        return "sent"

    send_receipt("A1", "someone@example.com")

    assert b"someone@example.com" not in path.read_bytes()


def test_a_wrong_call_is_not_saved_as_started(store):
    @once(store, key=lambda *args: "A1")
    def create_order(order_id):
        return "created"

    with pytest.raises(TypeError):
        create_order("A1", "too many")
    assert store.unknown() == []
    assert create_order("A1") == "created"


def test_a_file_from_version_0_2_0_still_works(path):
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE actions (action TEXT NOT NULL, key TEXT NOT NULL, status TEXT NOT NULL,"
        " result TEXT, updated_at REAL NOT NULL, PRIMARY KEY (action, key))"
    )
    db.execute("""INSERT INTO actions VALUES ('order', 'A1', 'done', '"created"', 1.0)""")
    db.execute("INSERT INTO actions VALUES ('order', 'A2', 'started', NULL, 2.0)")
    db.commit()
    db.close()
    orders = []

    SQLiteStore(path)  # opening it two times must work too
    store = SQLiteStore(path)
    create_order = once(store, key=by_order, name="order")(orders.append)

    assert create_order("A1") == "created"
    with pytest.raises(UnknownOutcome):
        create_order("A2")
    create_order("A3")
    assert orders == ["A3"]
    assert [(record.key, record.reason) for record in store.unknown()] == [("A2", "no_check")]


def test_a_file_from_version_0_3_0_still_works(path):
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE actions (action TEXT NOT NULL, key TEXT NOT NULL, status TEXT NOT NULL,"
        " result TEXT, updated_at REAL NOT NULL, arguments TEXT, PRIMARY KEY (action, key))"
    )
    db.execute("INSERT INTO actions VALUES ('order', 'A1', 'started', NULL, 2.0, 'a hash')")
    db.commit()
    db.close()

    store = SQLiteStore(path)

    (record,) = store.unknown()
    assert (record.key, record.updated_at) == ("A1", 2.0)
    assert (record.arguments, record.reason) == ("a hash", None)


def test_the_reason_is_saved_and_a_later_check_updates_it(call_once, path):
    answers = [ConnectionError("the shop is offline"), NOT_FOUND, "created"]

    def create_order(order_id, quantity=1):
        raise LostReply

    def find_order(order_id, quantity=1):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def saved():
        return SQLiteStore(path).get("order", "A1")  # like a new program that opens the file

    guarded = call_once(create_order, key=by_order, check=find_order)
    with pytest.raises(LostReply):
        guarded("A1")
    started = saved()
    assert started.reason is None  # nobody has tried again yet

    for reason in ("check_failed", "check_found_nothing"):
        with pytest.raises(UnknownOutcome) as caught:
            guarded("A1")
        assert caught.value.reason == saved().reason == reason
        assert caught.value.started_at == saved().updated_at == started.updated_at
        assert [record.reason for record in SQLiteStore(path).unknown()] == [reason]

    assert guarded("A1") == "created"
    assert (saved().status, saved().reason) == ("done", None)


def test_a_late_reason_does_not_change_an_action_that_is_done(store):
    store.start("order", "A1")
    store.mark_done("order", "A1", "created")
    store.set_reason("order", "A1", "check_found_nothing")

    record = store.get("order", "A1")
    assert (record.status, record.result, record.reason) == ("done", "created", None)


def test_a_call_that_comes_too_early_can_wait_and_ask_again(store):
    """The first call is healthy but slow. The second call must not look like a lost order."""
    is_running, may_finish = threading.Event(), threading.Event()
    orders = []

    @once(store, key=by_order, check=lambda order_id: NOT_FOUND)
    def create_order(order_id):
        orders.append(order_id)
        is_running.set()
        assert may_finish.wait(30)
        return "created"

    before = time.time()
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(create_order, "A1")
        assert is_running.wait(30)
        with pytest.raises(UnknownOutcome) as caught:
            create_order("A1")
        assert before <= caught.value.started_at <= time.time()
        may_finish.set()
        assert first.result() == "created"

    assert create_order("A1") == "created"
    assert orders == ["A1"]


def test_the_message_says_when_the_action_was_started():
    assert "started at 1970-01-01 00:00:05 UTC," in str(UnknownOutcome("order", "A1", started_at=5))
    assert "started before," in str(UnknownOutcome("order", "A1"))


def test_the_caller_still_gets_unknown_outcome_if_the_reason_cannot_be_saved(
    call_once, store, monkeypatch
):
    def create_order(order_id, quantity=1):
        raise LostReply

    def fail(*args):
        raise sqlite3.OperationalError("database is locked")

    guarded = call_once(create_order, key=by_order)
    with pytest.raises(LostReply):
        guarded("A1")
    monkeypatch.setattr(store, "set_reason", fail)
    with pytest.raises(UnknownOutcome):
        guarded("A1")


def test_started_is_written_with_the_safest_sqlite_setting(store):
    with store._connect() as db:
        assert db.execute("PRAGMA synchronous").fetchone() == (3,)  # 3 is EXTRA


def test_started_is_in_the_file_before_the_action_runs(store, path):
    @once(store, key=by_order)
    def create_order(order_id):
        return SQLiteStore(path).get("create_order", order_id).status

    assert create_order("A1") == "started"


def test_the_errors_can_travel_between_processes():
    unknown = pickle.loads(pickle.dumps(UnknownOutcome("order", "A1", "check_failed", 5.0)))
    conflict = pickle.loads(pickle.dumps(KeyConflict("order", "A1")))

    assert (unknown.action, unknown.key) == ("order", "A1")
    assert (unknown.reason, unknown.started_at) == ("check_failed", 5.0)
    assert (conflict.action, conflict.key) == ("order", "A1")
