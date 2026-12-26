"""The demos must keep printing what the README says."""

import subprocess
import sys
from pathlib import Path

EXAMPLES = Path(__file__).parents[1] / "examples"


def run_example(name):
    done = subprocess.run(
        [sys.executable, str(EXAMPLES / name)], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.splitlines()


def test_without_saferetry_the_shop_gets_two_orders():
    assert run_example("double_order.py") == ["The agent says: created", "Orders in the shop: 2"]


def test_with_saferetry_the_shop_gets_one_order():
    assert run_example("one_order.py") == ["The agent says: created", "Orders in the shop: 1"]
