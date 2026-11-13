"""The steps of the shop assistant."""

from langchain_openai import ChatOpenAI
from langgraph.graph import END
from langgraph.types import interrupt

from .config import MAX_ATTEMPTS, MAX_DOCUMENTS, MIN_RELEVANCE, MODEL_NAME
from .prompts import ANSWER_PROMPT, CLASSIFY_PROMPT
from .state import ShopState
from .tools import get_order

llm = ChatOpenAI(model=MODEL_NAME)
policy_index = None  # a vector store, set up at start-up


def classify_intent(state: ShopState) -> dict:
    """Decide what the customer is asking about: a policy, an order, or something else."""
    reply = llm.invoke([("system", CLASSIFY_PROMPT), ("user", state["message"])])
    return {"intent": reply.content.strip().lower()}


def route_by_intent(state: ShopState) -> str:
    return state.get("intent", "other")


def retrieve_policies(state: ShopState) -> dict:
    """Find the shop's policy documents that match the question."""
    hits = policy_index.similarity_search_with_score(state["message"], k=MAX_DOCUMENTS)
    return {"documents": [{"text": doc.page_content, "score": score} for doc, score in hits if score >= MIN_RELEVANCE]}


def look_up_order(state: ShopState) -> dict:
    """Read the customer's order."""
    try:
        return {"order": get_order.invoke({"order_id": state["message"].split()[-1]})}
    except Exception:
        return {"order": {"status": "unknown"}}


def write_answer(state: ShopState) -> dict:
    """Write the reply from the documents and the order."""
    context = "\n".join(d["text"] for d in state.get("documents", []))
    reply = llm.invoke([("system", ANSWER_PROMPT), ("user", f"{state['message']}\n\n{context}\n\n{state.get('order', '')}")])
    return {"answer": reply.content, "attempts": state.get("attempts", 0) + 1}


def check_answer(state: ShopState) -> dict:
    """Refuse an answer that is empty or promises something the shop does not do."""
    answer = state["answer"]
    if not answer.strip() or "guarantee" in answer.lower():
        return {"check": "rejected"}
    return {"check": "ok"}


def after_check(state: ShopState):
    if state["check"] == "ok":
        return END
    if state.get("attempts", 0) < MAX_ATTEMPTS:
        return "write_answer"
    return "escalate"


def escalate(state: ShopState) -> dict:
    """Hand the conversation to a person and wait for their reply."""
    reply = interrupt({"message": state["message"], "draft": state.get("answer")})
    return {"answer": reply}
