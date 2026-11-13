"""Tools of the trip planner. Invented."""

from langchain_core.tools import tool


@tool
def search_flights(origin: str, destination: str, date: str) -> list[dict]:
    """Flights between two cities on a date."""
    return []


@tool
def search_hotels(city: str, nights: int) -> list[dict]:
    """Hotels in a city."""
    return []
