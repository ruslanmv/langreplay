"""The state every step of the shop assistant reads and returns."""

from typing import TypedDict


class ShopState(TypedDict, total=False):
    message: str
    intent: str
    documents: list[dict]
    order: dict
    answer: str
    check: str
    attempts: int
