"""The shop's tools. The data is invented."""

from langchain_core.tools import tool

ORDERS = {"B-1001": {"status": "shipped", "carrier": "post", "items": ["The Quiet Orbit (e-book)"]}}
STOCK = {"The Quiet Orbit (paperback)": 12}


@tool
def get_order(order_id: str) -> dict:
    """The status and the items of one order."""
    return ORDERS.get(order_id, {"status": "unknown"})


@tool
def check_stock(title: str) -> int:
    """How many copies of a title are in the warehouse."""
    return STOCK.get(title, 0)
