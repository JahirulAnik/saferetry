"""Mistakes that are easy to make must not lose an order or send it two times."""

import asyncio
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from importlib.resources import files
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from saferetry import NOT_FOUND, KeyConflict, SQLiteStore, UnknownOutcome, once


class LostReply(Exception):
    """The order was sent, but the reply never came."""


class NotConnected(Exception):
    """The connection failed, so nothing was sent."""


class Size(Enum):
    SMALL = "small"
    LARGE = "large"


@pytest.fixture
def store(tmp_path):
    return SQLiteStore(tmp_path / "actions.db")


def by_order(order_id):
    return order_id


# The check function


@pytest.mark.parametrize("answer", [None, False, [], {}, ""])
def test_an_empty_answer_from_the_check_means_not_found(store, answer):
    @once(store, key=by_order, check=lambda order_id: answer)
    def create_order(order_id):
        raise LostReply

    with pytest.raises(LostReply):
        create_order("A1")
    with pytest.raises(UnknownOutcome) as caught:
        create_order("A1")

    assert caught.value.reason == "check_found_nothing"
    assert [record.key for record in store.unknown()] == ["A1"]


def test_an_empty_answer_from_an_async_check_means_not_found(store):
    async def find_order(order_id):
        pass  # the person forgot to return something

    @once(store, key=by_order, check=find_order)
    async def create_order(order_id):
        raise LostReply

    async def main():
        with pytest.raises(LostReply):
            await create_order("A1")
        with pytest.raises(UnknownOutcome) as caught:
            await create_order("A1")
        assert caught.value.reason == "check_found_nothing"

    asyncio.run(main())
    assert [record.key for record in store.unknown()] == ["A1"]


# The same key with other values


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (date(2026, 12, 28), date(2026, 12, 29)),
        (datetime(2026, 12, 28, 10), datetime(2026, 12, 28, 11)),
        (time(10), time(11)),
        (timedelta(days=1), timedelta(days=2)),
        (Decimal("5"), Decimal("500")),
        (UUID(int=1), UUID(int=2)),
        (Size.SMALL, Size.LARGE),
        (Path("a.pdf"), Path("b.pdf")),
        (b"one", b"two"),
        ({"red", "blue"}, {"red", "green"}),
        ({"days": [date(2026, 12, 28)]}, {"days": [date(2026, 12, 29)]}),
    ],
)
def test_the_same_key_with_another_value_is_a_conflict(store, first, second):
    booked = []

    @once(store, key=lambda room, details: room)
    def book(room, details):
        booked.append(details)
        return "booked"

    assert book("room 5", first) == "booked"
    assert book("room 5", first) == "booked"
    with pytest.raises(KeyConflict):
        book("room 5", second)
    assert booked == [first]


def test_a_pydantic_model_is_compared_by_its_values(store):
    pydantic = pytest.importorskip("pydantic")

    class Item(pydantic.BaseModel):
        name: str
        price: Decimal

    @once(store, key=lambda order_id, item: order_id)
    def create_order(order_id, item):
        return "created"

    assert create_order("A1", Item(name="phone", price="5")) == "created"
    assert create_order("A1", Item(name="phone", price="5")) == "created"
    with pytest.raises(KeyConflict):
        create_order("A1", Item(name="phone", price="500"))


def test_an_object_can_change_between_two_calls(store):
    pydantic = pytest.importorskip("pydantic")

    class Shop(pydantic.BaseModel):
        orders: list = []

        @once(store, key=lambda self, order_id: order_id)
        def create_order(self, order_id):
            self.orders.append(order_id)
            return "created"

    shop = Shop()
    assert shop.create_order("A1") == "created"
    assert shop.create_order("A1") == "created"
    assert shop.orders == ["A1"]


SET_PROGRAM = """
import sys
from saferetry import SQLiteStore, once

@once(SQLiteStore(sys.argv[1]), key=lambda order_id, colors: order_id)
def create_order(order_id, colors):
    return "created"

print(create_order("A1", {"red", "green", "blue", "black", "white"}))
"""


def test_a_set_is_the_same_after_a_restart(tmp_path):
    for seed in ("1", "2", "3"):  # Python uses another order for sets with every seed
        done = subprocess.run(
            [sys.executable, "-c", SET_PROGRAM, str(tmp_path / "actions.db")],
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert done.stdout.strip() == "created", done.stderr


def test_a_note_from_version_0_4_1_is_still_compared(store):
    # Version 0.4.1 saved this for book("room 5", date(2026, 12, 28), 2).
    old = "f3cda5ff4e3d4252754abd0694355f2e76201cb827a056beb890507694bbe406"
    store.start("book", "room 5", old)
    store.mark_done("book", "room 5", "booked")

    @once(store, key=lambda room, day, guests: room)
    def book(room, day, guests):
        raise AssertionError("this must not run")

    assert book("room 5", date(2026, 12, 28), 2) == "booked"
    with pytest.raises(KeyConflict):
        book("room 5", date(2026, 12, 28), 3)


# Arguments that change on every try


def test_an_ignored_argument_is_not_compared(store):
    @once(store, key=lambda order_id, quantity, trace: order_id, ignore=("trace",))
    def create_order(order_id, quantity, trace):
        return "created"

    assert create_order("A1", 1, trace="first try") == "created"
    assert create_order("A1", 1, trace="second try") == "created"
    with pytest.raises(KeyConflict, match="ignore"):
        create_order("A1", 2, trace="third try")


def test_ignore_can_be_one_name(store):
    @once(store, key=lambda order_id, trace: order_id, ignore="trace")
    def create_order(order_id, trace):
        return "created"

    assert create_order("A1", "first try") == create_order("A1", "second try") == "created"


def test_a_wrong_name_in_ignore_is_found_immediately(store):
    with pytest.raises(TypeError, match="confg"):

        @once(store, key=lambda order_id, config: order_id, ignore=("confg",))
        def create_order(order_id, config):
            return "created"


@pytest.mark.parametrize("use_async", [False, True])
def test_a_langgraph_tool_that_takes_config_asks_the_check(store, use_async):
    messages = pytest.importorskip("langchain_core.messages")
    runnables = pytest.importorskip("langchain_core.runnables")
    tools = pytest.importorskip("langchain_core.tools")
    graph = pytest.importorskip("langgraph.graph")
    prebuilt = pytest.importorskip("langgraph.prebuilt")
    types = pytest.importorskip("langgraph.types")
    orders, checks = [], []

    def find_order(order_id, config):
        checks.append(order_id)
        return "created" if order_id in orders else NOT_FOUND

    def create_order(order_id: str, config: runnables.RunnableConfig) -> str:
        """Create an order."""
        orders.append(order_id)
        raise LostReply

    async def create_order_async(order_id: str, config: runnables.RunnableConfig) -> str:
        """Create an order."""
        return create_order(order_id, config)

    guard = once(
        store,
        key=lambda order_id, config: order_id,
        name="create_order",
        check=find_order,
        ignore=("config",),
    )
    tool = tools.tool("create_order")(guard(create_order_async if use_async else create_order))
    builder = graph.StateGraph(graph.MessagesState)
    builder.add_node(
        "tools",
        prebuilt.ToolNode([tool]),
        retry_policy=types.RetryPolicy(initial_interval=0.01),
    )
    builder.add_edge(graph.START, "tools")
    app = builder.compile()

    for call_id in ("call-1", "call-2"):  # the agent asks two times for the same order
        call = {"name": "create_order", "id": call_id, "args": {"order_id": "A1"}}
        state = {"messages": [messages.AIMessage(content="", tool_calls=[call])]}
        result = asyncio.run(app.ainvoke(state)) if use_async else app.invoke(state)
        assert result["messages"][-1].content == "created"
    assert (orders, checks) == (["A1"], ["A1"])


@pytest.mark.parametrize("use_async", [False, True])
def test_a_langgraph_tool_that_makes_a_new_id_on_every_try(store, use_async):
    messages = pytest.importorskip("langchain_core.messages")
    tools = pytest.importorskip("langchain_core.tools")
    graph = pytest.importorskip("langgraph.graph")
    prebuilt = pytest.importorskip("langgraph.prebuilt")
    types = pytest.importorskip("langgraph.types")
    orders = []

    def call_key(phone, runtime):
        return f"{runtime.config['configurable']['thread_id']}:{runtime.tool_call_id}"

    def buy_phone(phone: str, runtime: prebuilt.ToolRuntime) -> str:
        """Buy a phone."""
        orders.append(uuid4())
        if len(orders) == 1:
            raise LostReply
        return "created"

    async def buy_phone_async(phone: str, runtime: prebuilt.ToolRuntime) -> str:
        """Buy a phone."""
        return buy_phone(phone, runtime)

    guard = once(store, key=call_key, name="buy_phone", ignore=("runtime",))
    tool = tools.tool("buy_phone")(guard(buy_phone_async if use_async else buy_phone))
    builder = graph.StateGraph(graph.MessagesState)
    builder.add_node(
        "tools",
        prebuilt.ToolNode([tool]),
        retry_policy=types.RetryPolicy(initial_interval=0.01),
    )
    builder.add_edge(graph.START, "tools")
    app = builder.compile()

    def ask(chat, call_id):
        call = {"name": "buy_phone", "id": call_id, "args": {"phone": "Nokia"}}
        state = {"messages": [messages.AIMessage(content="", tool_calls=[call])]}
        config = {"configurable": {"thread_id": chat}}
        result = asyncio.run(app.ainvoke(state, config)) if use_async else app.invoke(state, config)
        return result["messages"][-1].content

    with pytest.raises(UnknownOutcome):  # the reply is lost, and LangGraph tries again
        ask("chat-1", "call-1")
    assert len(orders) == 1

    assert ask("chat-2", "call-1") == "created"  # another chat can use the same call ID
    assert ask("chat-1", "call-2") == "created"  # the agent asks again, so it is a new call
    assert len(orders) == 3


# Errors that are safe to retry


def test_a_safe_error_removes_only_its_own_note(store):
    """A person forgets the first try too early. It is still running, and then it fails."""
    first_runs, first_may_fail = threading.Event(), threading.Event()
    orders = []

    @once(store, key=by_order, safe_errors=(NotConnected,))
    def create_order(order_id):
        if not first_runs.is_set():
            first_runs.set()
            assert first_may_fail.wait(30)
            raise NotConnected
        orders.append(order_id)
        raise LostReply

    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(create_order, "A1")
        assert first_runs.wait(30)
        store.forget("create_order", "A1")
        with pytest.raises(LostReply):
            create_order("A1")
        first_may_fail.set()
        assert isinstance(first.exception(30), NotConnected)

    with pytest.raises(UnknownOutcome):
        create_order("A1")
    assert orders == ["A1"]


def test_a_safe_error_in_an_async_function_removes_only_its_own_note(store):
    orders = []

    async def main():
        first_runs, first_may_fail = asyncio.Event(), asyncio.Event()

        @once(store, key=by_order, safe_errors=(NotConnected,))
        async def create_order(order_id):
            if not first_runs.is_set():
                first_runs.set()
                await first_may_fail.wait()
                raise NotConnected
            orders.append(order_id)
            raise LostReply

        first = asyncio.create_task(create_order("A1"))
        await first_runs.wait()
        store.forget("create_order", "A1")
        with pytest.raises(LostReply):
            await create_order("A1")
        first_may_fail.set()
        with pytest.raises(NotConnected):
            await first
        with pytest.raises(UnknownOutcome):
            await create_order("A1")

    asyncio.run(main())
    assert orders == ["A1"]


def test_a_safe_error_does_not_remove_an_action_that_is_done(store):
    @once(store, key=by_order, safe_errors=(NotConnected,))
    def create_order(order_id):
        store.mark_done("create_order", order_id, "found by hand")
        raise NotConnected

    with pytest.raises(NotConnected):
        create_order("A1")
    assert create_order("A1") == "found by hand"


@pytest.mark.parametrize("safe_errors", [NotConnected, [NotConnected], {NotConnected}])
def test_safe_errors_can_be_a_list_or_one_error(store, safe_errors):
    tries = []

    @once(store, key=by_order, safe_errors=safe_errors)
    def create_order(order_id):
        tries.append(order_id)
        if len(tries) == 1:
            raise NotConnected
        return "created"

    with pytest.raises(NotConnected):
        create_order("A1")
    assert create_order("A1") == "created"


def test_wrong_safe_errors_are_found_immediately(store):
    with pytest.raises(TypeError, match="error classes"):
        once(store, key=by_order, safe_errors=("NotConnected",))


# The file


def test_the_program_can_change_its_folder(tmp_path, monkeypatch):
    (tmp_path / "other").mkdir()
    monkeypatch.chdir(tmp_path)
    store = SQLiteStore("actions.db")
    store.start("order", "A1")

    monkeypatch.chdir(tmp_path / "other")

    assert [record.key for record in store.unknown()] == ["A1"]


def test_type_checkers_can_read_the_types():
    assert files("saferetry").joinpath("py.typed").is_file()
