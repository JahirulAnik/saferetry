import asyncio
import inspect
import subprocess
import sys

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
    async def create_order(order_id):
        await asyncio.sleep(0)
        orders.append(order_id)
        return {"number": len(orders)}

    async def main():
        return [await create_order("A1"), await create_order("A1"), await create_order("A2")]

    assert inspect.iscoroutinefunction(create_order)
    assert asyncio.run(main()) == [{"number": 1}, {"number": 1}, {"number": 2}]
    assert orders == ["A1", "A2"]


def test_a_lost_reply_is_not_sent_again(store):
    orders = []

    @once(store, key=by_order)
    async def create_order(order_id):
        orders.append(order_id)
        raise LostReply

    async def main():
        with pytest.raises(LostReply):
            await create_order("A1")
        for _ in range(3):
            with pytest.raises(UnknownOutcome):
                await create_order("A1")

    asyncio.run(main())
    assert orders == ["A1"]


@pytest.mark.parametrize("async_check", [True, False])
def test_check_finds_the_action_after_a_lost_reply(store, async_check):
    orders, checks = [], []

    def find_order(order_id):
        checks.append(order_id)
        return "created" if order_id in orders else NOT_FOUND

    async def find_order_async(order_id):
        await asyncio.sleep(0)
        return find_order(order_id)

    @once(store, key=by_order, check=find_order_async if async_check else find_order)
    async def create_order(order_id):
        orders.append(order_id)
        raise LostReply

    async def main():
        with pytest.raises(LostReply):
            await create_order("A1")
        return [await create_order("A1"), await create_order("A1")]

    assert asyncio.run(main()) == ["created", "created"]
    assert orders == ["A1"]
    assert checks == ["A1"]  # the answer is saved, so it asks only once


def test_not_found_stops_and_does_not_run_the_action_again(store):
    calls = []

    async def find_order(order_id):
        return NOT_FOUND

    @once(store, key=by_order, check=find_order)
    async def create_order(order_id):
        calls.append(order_id)
        raise LostReply

    async def main():
        with pytest.raises(LostReply):
            await create_order("A1")
        with pytest.raises(UnknownOutcome):
            await create_order("A1")

    asyncio.run(main())
    assert calls == ["A1"]


def test_a_safe_error_can_be_tried_again(store):
    tries = []

    @once(store, key=by_order, safe_errors=(NotConnected,))
    async def create_order(order_id):
        tries.append(order_id)
        if len(tries) == 1:
            raise NotConnected
        return "created"

    async def main():
        with pytest.raises(NotConnected):
            await create_order("A1")
        return [await create_order("A1"), await create_order("A1")]

    assert asyncio.run(main()) == ["created", "created"]
    assert len(tries) == 2


def test_fifty_tasks_place_one_order(store):
    orders = []

    @once(store, key=by_order)
    async def create_order(order_id):
        orders.append(order_id)
        await asyncio.sleep(0.01)
        return "created"

    async def main():
        return await asyncio.gather(
            *(create_order("A1") for _ in range(50)), return_exceptions=True
        )

    answers = asyncio.run(main())

    assert orders == ["A1"]
    assert "created" in answers
    assert all(a == "created" or isinstance(a, UnknownOutcome) for a in answers)


def test_a_cancelled_action_is_not_run_again(store):
    orders = []

    async def main():
        order_was_sent = asyncio.Event()

        @once(store, key=by_order)
        async def create_order(order_id):
            orders.append(order_id)
            order_was_sent.set()
            await asyncio.sleep(60)  # waiting for the reply

        task = asyncio.create_task(create_order("A1"))
        await order_was_sent.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(UnknownOutcome):
            await create_order("A1")

    asyncio.run(main())
    assert orders == ["A1"]


def test_an_object_with_an_async_call_works(store):
    class CreateOrder:
        orders = []

        async def __call__(self, order_id):
            self.orders.append(order_id)
            return "created"

    create_order = once(store, key=by_order, name="order")(CreateOrder())

    async def main():
        return [await create_order("A1"), await create_order("A1")]

    assert asyncio.run(main()) == ["created", "created"]
    assert CreateOrder.orders == ["A1"]


def test_async_and_normal_functions_share_one_notebook(store):
    async def create_order_async(order_id):
        return "async"

    first = once(store, key=by_order, name="order")(create_order_async)
    second = once(store, key=by_order, name="order")(lambda order_id: "normal")

    assert asyncio.run(first("A1")) == "async"
    assert second("A1") == "async"


PROGRAM = """
import asyncio, os, sys
from saferetry import SQLiteStore, UnknownOutcome, once

folder, crash = sys.argv[1], sys.argv[2] == "crash"

@once(SQLiteStore(folder + "/actions.db"), key=lambda order_id: order_id)
async def create_order(order_id):
    with open(folder + "/orders.txt", "a") as shop:
        shop.write(order_id + "\\n")
    if crash:
        os._exit(9)  # the program dies right after the order is sent
    return "created"

try:
    print(asyncio.run(create_order("A1")))
except UnknownOutcome:
    print("unknown")
"""


def test_a_crash_and_restart_does_not_repeat_the_action(tmp_path):
    def run(mode):
        return subprocess.run(
            [sys.executable, "-c", PROGRAM, str(tmp_path), mode],
            capture_output=True,
            text=True,
            timeout=30,
        )

    assert run("crash").returncode == 9
    assert run("normal").stdout.strip() == "unknown"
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
    async def create_order(order_id: str) -> str:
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
    state = {"messages": [messages.AIMessage(content="", tool_calls=[call])]}

    with pytest.raises(UnknownOutcome):
        asyncio.run(builder.compile().ainvoke(state))
    assert orders == ["A1"]
