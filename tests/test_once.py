import pickle
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from saferetry import NOT_FOUND, SQLiteStore, UnknownOutcome, once


class LostReply(Exception):
    """The order was sent, but the reply never came."""


class NotConnected(Exception):
    """The connection failed, so nothing was sent."""


@pytest.fixture
def store(tmp_path):
    return SQLiteStore(tmp_path / "actions.db")


def by_order(order_id):
    return order_id


def test_the_same_key_runs_the_action_once(store):
    orders = []

    @once(store, key=by_order)
    def create_order(order_id):
        orders.append(order_id)
        return {"number": len(orders)}

    assert create_order("A1") == {"number": 1}
    assert create_order("A1") == {"number": 1}
    assert create_order("A2") == {"number": 2}
    assert orders == ["A1", "A2"]


def test_a_result_of_none_is_also_remembered(store):
    orders = []
    create_order = once(store, key=by_order, name="order")(orders.append)

    assert create_order("A1") is None
    assert create_order("A1") is None
    assert orders == ["A1"]


def test_a_lost_reply_is_not_sent_again(store):
    orders = []

    @once(store, key=by_order)
    def create_order(order_id):
        orders.append(order_id)
        raise LostReply

    with pytest.raises(LostReply):
        create_order("A1")
    for _ in range(3):
        with pytest.raises(UnknownOutcome) as error:
            create_order("A1")

    assert (error.value.action, error.value.key) == ("create_order", "A1")
    assert orders == ["A1"]


def test_check_finds_the_action_after_a_lost_reply(store):
    orders, checks = [], []

    def find_order(order_id):
        checks.append(order_id)
        return "created" if order_id in orders else NOT_FOUND

    @once(store, key=by_order, check=find_order)
    def create_order(order_id):
        orders.append(order_id)
        raise LostReply

    with pytest.raises(LostReply):
        create_order("A1")

    assert create_order("A1") == "created"
    assert create_order("A1") == "created"
    assert orders == ["A1"]
    assert checks == ["A1"]  # the answer is saved, so it asks only once


def test_not_found_stops_and_does_not_run_the_action_again(store):
    calls = []

    @once(store, key=by_order, check=lambda order_id: NOT_FOUND)
    def create_order(order_id):
        calls.append(order_id)
        raise LostReply

    with pytest.raises(LostReply):
        create_order("A1")
    with pytest.raises(UnknownOutcome):
        create_order("A1")
    assert calls == ["A1"]


def test_a_safe_error_can_be_tried_again(store):
    tries = []

    @once(store, key=by_order, safe_errors=(NotConnected,))
    def create_order(order_id):
        tries.append(order_id)
        if len(tries) == 1:
            raise NotConnected
        return "created"

    with pytest.raises(NotConnected):
        create_order("A1")
    assert create_order("A1") == "created"
    assert create_order("A1") == "created"
    assert len(tries) == 2


def test_a_person_can_settle_an_unknown_action(store):
    tries = []

    @once(store, key=by_order)
    def create_order(order_id):
        tries.append(order_id)
        if len(tries) <= 2:
            raise LostReply
        return "created"

    for order_id in ("A1", "A2"):
        with pytest.raises(LostReply):
            create_order(order_id)

    store.mark_done("create_order", "A1", "found by hand")
    store.forget("create_order", "A2")

    assert create_order("A1") == "found by hand"
    assert create_order("A2") == "created"
    assert tries == ["A1", "A2", "A2"]


def test_a_result_that_is_not_json_does_not_cause_a_second_run(store):
    calls = []

    @once(store, key=by_order)
    def create_order(order_id):
        calls.append(order_id)
        return object()

    with pytest.raises(TypeError, match="JSON"):
        create_order("A1")
    with pytest.raises(UnknownOutcome):
        create_order("A1")
    assert calls == ["A1"]


def test_twenty_threads_place_one_order(store):
    orders = []
    everyone_is_ready = threading.Barrier(20)

    @once(store, key=by_order)
    def create_order(order_id):
        orders.append(order_id)
        return "created"

    def call(_):
        everyone_is_ready.wait(timeout=20)
        try:
            return create_order("A1")
        except UnknownOutcome:
            return "unknown"

    with ThreadPoolExecutor(20) as pool:
        answers = list(pool.map(call, range(20)))

    assert orders == ["A1"]
    assert set(answers) <= {"created", "unknown"}
    assert "created" in answers


PROGRAM = """
import os, sys
from saferetry import SQLiteStore, UnknownOutcome, once

folder, crash = sys.argv[1], sys.argv[2] == "crash"

@once(SQLiteStore(folder + "/actions.db"), key=lambda order_id: order_id)
def create_order(order_id):
    with open(folder + "/orders.txt", "a") as shop:
        shop.write(order_id + "\\n")
    if crash:
        os._exit(9)  # the program dies right after the order is sent
    return "created"

try:
    print(create_order("A1"))
except UnknownOutcome:
    print("unknown")
"""


def start_program(folder, mode):
    return subprocess.Popen(
        [sys.executable, "-c", PROGRAM, str(folder), mode], stdout=subprocess.PIPE, text=True
    )


def test_a_crash_and_restart_does_not_repeat_the_action(tmp_path):
    crashed = start_program(tmp_path, "crash")
    crashed.communicate(timeout=30)
    assert crashed.returncode == 9

    output, _ = start_program(tmp_path, "normal").communicate(timeout=30)

    assert output.strip() == "unknown"
    assert (tmp_path / "orders.txt").read_text() == "A1\n"


def test_many_programs_at_the_same_time_place_one_order(tmp_path):
    programs = [start_program(tmp_path, "normal") for _ in range(8)]
    outputs = [program.communicate(timeout=60)[0].strip() for program in programs]

    assert [program.returncode for program in programs] == [0] * 8
    assert set(outputs) <= {"created", "unknown"}
    assert (tmp_path / "orders.txt").read_text() == "A1\n"


def test_langgraph_stops_when_the_result_is_unknown(store):
    messages = pytest.importorskip("langchain_core.messages")
    tools = pytest.importorskip("langchain_core.tools")
    graph = pytest.importorskip("langgraph.graph")
    prebuilt = pytest.importorskip("langgraph.prebuilt")
    types = pytest.importorskip("langgraph.types")
    orders = []

    @tools.tool
    @once(store, key=by_order)
    def create_order(order_id: str) -> str:
        """Create an order."""
        orders.append(order_id)
        raise LostReply

    builder = graph.StateGraph(graph.MessagesState)
    builder.add_node(
        "tools",
        prebuilt.ToolNode([create_order]),
        retry_policy=types.RetryPolicy(initial_interval=0.01, max_attempts=5),
    )
    builder.add_edge(graph.START, "tools")
    call = {"name": "create_order", "id": "call-1", "args": {"order_id": "A1"}}

    with pytest.raises(UnknownOutcome):
        builder.compile().invoke({"messages": [messages.AIMessage(content="", tool_calls=[call])]})
    assert orders == ["A1"]


@pytest.mark.parametrize("bad_key", [None, 1.5, True, ["A1"], object()])
def test_a_key_must_be_simple(store, bad_key):
    create_order = once(store, key=lambda order_id: order_id, name="order")(lambda order_id: "x")
    with pytest.raises(TypeError, match="str or an int"):
        create_order(bad_key)


def test_an_empty_key_is_refused(store):
    create_order = once(store, key=by_order, name="order")(lambda order_id: "created")
    with pytest.raises(ValueError, match="empty"):
        create_order("")


def test_generator_functions_are_refused_clearly(store):
    def create_order(order_id):
        yield "created"

    with pytest.raises(TypeError, match="generator"):
        once(store, key=by_order)(create_order)


def test_an_async_check_needs_an_async_function(store):
    async def find_order(order_id):
        return "created"

    with pytest.raises(TypeError, match="async check"):
        once(store, key=by_order, check=find_order, name="order")(lambda order_id: "created")


def test_unknown_outcome_can_travel_between_processes():
    error = pickle.loads(pickle.dumps(UnknownOutcome("order", "A1")))
    assert (error.action, error.key) == ("order", "A1")
