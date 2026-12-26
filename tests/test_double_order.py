import runpy
from pathlib import Path

DEMO = Path(__file__).parents[1] / "examples" / "double_order.py"


def test_without_saferetry_the_shop_gets_two_orders():
    demo = runpy.run_path(str(DEMO))

    orders = demo["main"]()

    assert orders == [{"order_id": "A1"}, {"order_id": "A1"}]
