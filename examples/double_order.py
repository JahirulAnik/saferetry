"""Show the bug: one tool call, but the shop gets two orders.

Based on https://github.com/langchain-ai/langgraph/issues/9622

Run it with:  python examples/double_order.py
"""

import http.server
import json
import threading

import httpx
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import RetryPolicy


class Shop:
    """A small fake shop. It saves every order, but its first reply gets lost."""

    def __init__(self):
        self.orders = []
        shop = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                size = int(self.headers["Content-Length"])
                shop.orders.append(json.loads(self.rfile.read(size)))
                if len(shop.orders) == 1:
                    # The order is saved, but the shop never answers.
                    self.close_connection = True
                    return
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def do_GET(self):
                body = json.dumps(shop.orders).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/orders"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def run_agent(create_order):
    """Run a LangGraph agent step that calls create_order one time."""
    order_tool = tool(create_order)
    call = {"name": order_tool.name, "id": "call-1", "args": {"order_id": "A1"}}

    graph = StateGraph(MessagesState)
    retry = RetryPolicy(initial_interval=0.01)  # LangGraph's normal retry rules, only faster
    graph.add_node("tools", ToolNode([order_tool]), retry_policy=retry)
    graph.add_edge(START, "tools")
    result = graph.compile().invoke({"messages": [AIMessage(content="", tool_calls=[call])]})
    return result["messages"][-1].content


def main():
    with Shop() as shop:

        def create_order(order_id: str) -> str:
            """Create an order."""
            httpx.post(shop.url, json={"order_id": order_id}).raise_for_status()
            return "created"

        answer = run_agent(create_order)

    print("The agent says:", answer)
    print("Orders in the shop:", len(shop.orders))


if __name__ == "__main__":
    main()
