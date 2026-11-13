"""Tools of the research assistant. Invented."""

from langchain_core.tools import tool


@tool
def web_search(query: str) -> list[dict]:
    """Search the web and return titles, links and snippets."""
    return []


@tool
def fetch_page(url: str) -> str:
    """Download one page as text."""
    return ""
