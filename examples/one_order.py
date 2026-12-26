"""Show the fix: the same agent and the same lost reply, but only one order.

Run it with:  python examples/one_order.py
"""

import tempfile
from pathlib import Path

import httpx
from double_order import Shop, run_agent

from saferetry import NOT_FOUND, SQLiteStore, once


def main():
    with tempfile.TemporaryDirectory() as folder, Shop() as shop:
        # A real program would keep this file, so that it survives a restart.
        store = SQLiteStore(Path(folder) / "actions.db")

        def find_order(order_id):
            """Ask the shop if it already has this order."""
            orders = httpx.get(shop.url).raise_for_status().json()
            return "created" if {"order_id": order_id} in orders else NOT_FOUND

        @once(store, key=lambda order_id: order_id, check=find_order)
        def create_order(order_id: str) -> str:
            """Create an order."""
            httpx.post(shop.url, json={"order_id": order_id}).raise_for_status()
            return "created"

        answer = run_agent(create_order)

    print("The agent says:", answer)
    print("Orders in the shop:", len(shop.orders))


if __name__ == "__main__":
    main()
