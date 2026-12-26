# saferetry

Stop AI agents and retries from doing the same action twice.

> **Status:** just started. The bug demo works. The fix is not written yet.

## The problem

1. An AI agent sends an order to a shop.
2. The shop saves the order, but its reply gets lost.
3. The agent thinks the order failed, so it tries again.
4. The shop now has two orders.

The same thing can happen with emails, payments and support tickets.
This demo is based on [LangGraph issue 9622](https://github.com/langchain-ai/langgraph/issues/9622).

## See the bug

You need Python 3.10 or newer.

```sh
pip install -e ".[dev]"
python examples/double_order.py
```

It prints:

```
The agent says: created
Orders in the shop: 2
```

## The plan for version 0.1

One line above a function will protect it. This does not work yet:

```python
@once(store, key=lambda order_id: order_id)
def create_order(order_id):
    ...
```

- [x] Show the bug
- [ ] Save "started" and "done" for each action in a SQLite file
- [ ] Add `@once`, so the same key runs the action only one time
- [ ] Stop with an `UnknownOutcome` error when nobody knows if the action happened
- [ ] Let the user give a function that checks if the action happened
- [ ] Show the demo again with 1 order

## Run the tests

```sh
pytest
```

## License

MIT
