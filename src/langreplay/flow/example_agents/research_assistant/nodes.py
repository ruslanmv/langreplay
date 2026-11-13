"""Steps of the research assistant."""

from langchain_openai import ChatOpenAI

from .tools import fetch_page, web_search

MODEL_NAME = "example-chat-model"
MAX_ROUNDS = 3
MAX_SOURCES = 6
PLAN_PROMPT = "Break the question into at most four search queries. One per line."
DRAFT_PROMPT = "Write a short report that answers the question. Cite every claim with the number of its source."
CRITIC_PROMPT = "List claims in the draft that no source supports. Answer OK when there are none."

llm = ChatOpenAI(model=MODEL_NAME)


def plan_queries(state: dict) -> dict:
    """Turn the question into search queries."""
    reply = llm.invoke([("system", PLAN_PROMPT), ("user", state["question"])])
    return {"queries": reply.content.splitlines(), "round": state.get("round", 0) + 1}


def gather_sources(state: dict) -> dict:
    """Search the web for every query and read the best pages."""
    sources = []
    for query in state["queries"]:
        try:
            for hit in web_search.invoke({"query": query})[:MAX_SOURCES]:
                sources.append({"url": hit["url"], "text": fetch_page.invoke({"url": hit["url"]})})
        except Exception:
            continue
    return {"sources": sources}


def write_draft(state: dict) -> dict:
    """Write the report from the sources."""
    reply = llm.invoke([("system", DRAFT_PROMPT), ("user", f"{state['question']}\n\n{state['sources']}")])
    return {"draft": reply.content}


def critique_draft(state: dict) -> dict:
    """Look for claims in the draft that no source supports."""
    reply = llm.invoke([("system", CRITIC_PROMPT), ("user", f"{state['draft']}\n\n{state['sources']}")])
    return {"critique": reply.content}


def after_critique(state: dict):
    if state["critique"].strip() == "OK":
        return "publish_report"
    if state["round"] < MAX_ROUNDS:
        return "plan_queries"
    return "publish_report"


def publish_report(state: dict) -> dict:
    """Return the report, with a note when the critic still had objections."""
    note = "" if state["critique"].strip() == "OK" else "\n\nOpen objections:\n" + state["critique"]
    return {"report": state["draft"] + note}
