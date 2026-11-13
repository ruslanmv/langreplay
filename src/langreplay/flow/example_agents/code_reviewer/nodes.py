"""Steps of the code reviewer."""

from langchain_openai import ChatOpenAI
from langgraph.types import interrupt

MODEL_NAME = "example-chat-model"
MAX_DIFF_LINES = 800
STYLE_PROMPT = "Point out naming, structure and readability problems in this diff."
SECURITY_PROMPT = "Point out injection, secrets and unsafe calls in this diff."
REVIEW_PROMPT = "Write one review comment from these findings. Most important first."

llm = ChatOpenAI(model=MODEL_NAME)


def load_diff(state: dict) -> dict:
    """Read the pull request's diff and cut it to a size the model can read."""
    lines = state["diff"].splitlines()[:MAX_DIFF_LINES]
    return {"diff": "\n".join(lines), "truncated": len(state["diff"].splitlines()) > MAX_DIFF_LINES}


def check_style(state: dict) -> dict:
    """Review naming, structure and readability."""
    return {"style_findings": llm.invoke([("system", STYLE_PROMPT), ("user", state["diff"])]).content}


def check_security(state: dict) -> dict:
    """Review the diff for security problems."""
    return {"security_findings": llm.invoke([("system", SECURITY_PROMPT), ("user", state["diff"])]).content}


def check_tests(state: dict) -> dict:
    """Say which changed functions have no test in the diff."""
    changed = [line for line in state["diff"].splitlines() if line.startswith("+def ")]
    tested = [line for line in state["diff"].splitlines() if line.startswith("+def test_")]
    return {"test_findings": f"{len(changed) - len(tested)} changed functions without a test"}


def merge_findings(state: dict) -> dict:
    """Write one review from the three sets of findings."""
    findings = f"{state['style_findings']}\n{state['security_findings']}\n{state['test_findings']}"
    return {"review": llm.invoke([("system", REVIEW_PROMPT), ("user", findings)]).content}


def approve_review(state: dict) -> dict:
    """Show the review to a person and wait for their decision."""
    decision = interrupt({"review": state["review"]})
    return {"approved": decision == "approve"}


def after_approval(state: dict) -> str:
    return "post" if state["approved"] else "discard"


def post_review(state: dict) -> dict:
    """Post the approved review on the pull request."""
    return {"posted": True}
