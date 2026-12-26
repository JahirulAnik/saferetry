# saferetry

Stop AI agents and retries from doing the same action twice.

## The problem

1. An AI agent sends an order to a shop.
2. The shop saves the order, but its reply gets lost.
3. The agent thinks the order failed, so it tries again.
4. The shop now has two orders.

The same thing can happen with emails, payments and support tickets.
[LangGraph issue 9622](https://github.com/langchain-ai/langgraph/issues/9622) is a real example.

## The fix

Install it:

```sh
pip install saferetry
```

Then add one line above the function that does the action:

```python
import httpx
from saferetry import SQLiteStore, once

store = SQLiteStore("actions.db")

@once(store, key=lambda order_id: order_id)
def create_order(order_id):
    httpx.post("https://shop.example/orders", json={"order_id": order_id}).raise_for_status()
    return "created"
```

saferetry writes every action in a small notebook, which is a SQLite file on your disk.
The `key` is the name of one action, such as the order number.

| What the notebook says | What saferetry does |
| --- | --- |
| Nothing yet | Writes "started", runs the action, then writes "done" with the result |
| Done | Returns the saved result and does not run the action again |
| Started, but not done | Does not run the action again. Nobody knows if it happened, so it raises `UnknownOutcome`. |

It works with normal and async Python functions, so you can use it with LangGraph or without any agent tool.
In LangGraph, put `@tool` above `@once`.

If the same key comes back with **different arguments**, it is a different action and not a retry.
Then saferetry raises `KeyConflict`. It does not run the action and does not return the old result.

## Try it

You need Python 3.10 or newer. Download this repo, open its folder, and run:

```sh
pip install -e ".[dev]"
python examples/double_order.py
python examples/one_order.py
```

The first demo shows the bug, and the second shows the fix:

```
The agent says: created
Orders in the shop: 2

The agent says: created
Orders in the shop: 1
```

## When the result is unknown

**Let your code check.** Give a function that asks the service if the action happened.
saferetry calls it with the same arguments, but only when the result is unknown.
Return the result if the action happened, and `NOT_FOUND` if you cannot find it.

```python
from saferetry import NOT_FOUND

def find_order(order_id):
    reply = httpx.get(f"https://shop.example/orders/{order_id}")
    return "created" if reply.status_code == 200 else NOT_FOUND

@once(store, key=lambda order_id: order_id, check=find_order)
def create_order(order_id):
    ...
```

After `NOT_FOUND`, saferetry still raises `UnknownOutcome`. The first try may still be running,
or the service may be slow to show it.

The error tells you why the result is unknown:

| `error.reason` | What it means |
| --- | --- |
| `"no_check"` | You gave no check function |
| `"check_found_nothing"` | The check function ran and returned `NOT_FOUND` |
| `"check_failed"` | The check function raised an error, which is in `error.__cause__` |

**Or decide by hand.** Look at the service yourself, then write the answer in the notebook:

```python
for record in store.unknown():
    print(record.action, record.key)

store.mark_done("create_order", "A1", "created")  # it happened
store.forget("create_order", "A2")  # it did not happen, so it can run again
```

## Async functions

Since version 0.2.0, `@once` works the same way with async functions, and `check` can be async too:

```python
async def find_order(order_id):
    async with httpx.AsyncClient() as client:
        reply = await client.get(f"https://shop.example/orders/{order_id}")
    return "created" if reply.status_code == 200 else NOT_FOUND

@once(store, key=lambda order_id: order_id, check=find_order)
async def create_order(order_id):
    async with httpx.AsyncClient() as client:
        reply = await client.post("https://shop.example/orders", json={"order_id": order_id})
    reply.raise_for_status()
    return "created"
```

If the task is cancelled while the action runs, the result is unknown, so it is not run again.
It needs asyncio. Trio is not supported.

## Errors that are safe to retry

Some errors prove that nothing was sent. List them, and the action can run again after them:

```python
@once(store, key=lambda order_id: order_id, safe_errors=(httpx.ConnectError,))
def create_order(order_id):
    ...
```

Do not list timeouts here. After a timeout, the service may have done the action.

## Limits

- No library can promise "exactly once" for every service. When saferetry does not know, it stops
  and does not guess.
- Choose the key with care. If two different orders have the same key, the second one is not sent,
  and you get a `KeyConflict` error.
- `KeyConflict` compares text, numbers, lists and dicts. For other objects, such as a date or a
  client, it compares only the type. The file keeps a hash of the arguments, not their text.
- If two functions have the same name and share a file, give each one its own `name="..."`.
- If you rename a function, saferetry forgets its old actions. Use `name="..."` to keep them.
- saferetry cannot tell "still running" from "crashed". Both count as unknown.
- Results are saved as JSON, so return text, numbers, lists or dicts. A repeated call gets the JSON
  version, so a tuple comes back as a list.
- The file works for many programs on one computer. Do not put it on a network drive.
- Generator functions (functions with `yield`) do not work.

## Run the tests

```sh
pytest
```

## License

MIT
