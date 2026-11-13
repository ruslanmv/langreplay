"""Tools of the SQL analyst. Invented."""

from langchain_core.tools import tool


@tool
def list_tables() -> list[str]:
    """The tables of the database."""
    return []


@tool
def describe_table(name: str) -> str:
    """The columns of one table."""
    return ""


@tool
def run_query(sql: str) -> list[dict]:
    """Run a read-only query and return its rows."""
    return []


TOOLS = [list_tables, describe_table, run_query]
