"""The SQL analyst's workflow: the model and its tools in a loop, then a check on the query."""

from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import RetryPolicy

from .tools import TOOLS

MODEL_NAME = "example-chat-model"
MAX_TOOL_CALLS = 8
SYSTEM_PROMPT = "You answer questions about the database. Look at the tables before you write a query."
FORBIDDEN_WORDS = ("insert", "update", "delete", "drop", "alter")

llm = ChatOpenAI(model=MODEL_NAME).bind_tools(TOOLS)


def call_model(state: dict) -> dict:
    """Ask the model for the next step: a tool call, or the final answer."""
    reply = llm.invoke([("system", SYSTEM_PROMPT), *state["messages"]])
    return {"messages": [reply], "tool_calls": state.get("tool_calls", 0) + len(reply.tool_calls)}


def next_step(state: dict) -> str:
    last = state["messages"][-1]
    if last.tool_calls and state["tool_calls"] <= MAX_TOOL_CALLS:
        return "tools"
    return "done"


def check_query(state: dict) -> dict:
    """Refuse an answer built on a query that could change data."""
    queries = [m.content.lower() for m in state["messages"] if getattr(m, "name", "") == "run_query"]
    return {"safe": not any(word in q for q in queries for word in FORBIDDEN_WORDS)}


def after_check(state: dict) -> str:
    return "ok" if state["safe"] else "refuse"


def refuse(state: dict) -> dict:
    """Answer that the question needs a query this agent may not run."""
    return {"answer": "This question needs a query that changes data, which I may not run."}


def summarise(state: dict) -> dict:
    """Write the answer from the query results."""
    return {"answer": llm.invoke([("system", "Answer in two sentences."), *state["messages"]]).content}


builder = StateGraph(dict)
builder.add_node("call_model", call_model, retry=RetryPolicy(max_attempts=3))
builder.add_node("tools", ToolNode(TOOLS))
builder.add_node("check_query", check_query)
builder.add_node("summarise", summarise)
builder.add_node("refuse", refuse)

builder.add_edge(START, "call_model")
builder.add_conditional_edges("call_model", next_step, {"tools": "tools", "done": "check_query"})
builder.add_edge("tools", "call_model")
builder.add_conditional_edges("check_query", after_check, {"ok": "summarise", "refuse": "refuse"})
builder.add_edge("summarise", END)
builder.add_edge("refuse", END)

sql_analyst = builder.compile()
