"""The document extractor's workflow: one extraction per section, merged and checked against a schema."""

from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy, Send

MODEL_NAME = "example-chat-model"
SECTION_SIZE = 2000
MAX_PASSES = 2
REQUIRED_FIELDS = ("title", "parties", "start_date", "amount")
EXTRACT_PROMPT = "Extract the fields title, parties, start_date and amount from this section as JSON. Use null when absent."

llm = ChatOpenAI(model=MODEL_NAME)


def split_document(state: dict) -> dict:
    """Cut the document into sections of a fixed size."""
    text = state["document"]
    return {"sections": [text[i:i + SECTION_SIZE] for i in range(0, len(text), SECTION_SIZE)], "passes": state.get("passes", 0) + 1}


def fan_out(state: dict):
    return [Send("extract_fields", {"section": section}) for section in state["sections"]]


def extract_fields(state: dict) -> dict:
    """Read the fields from one section."""
    reply = llm.with_structured_output(dict).invoke([("system", EXTRACT_PROMPT), ("user", state["section"])])
    return {"partials": [reply]}


def merge_fields(state: dict) -> dict:
    """Combine the sections' results: the first value found for each field wins."""
    merged = {}
    for partial in state["partials"]:
        for key, value in partial.items():
            if value is not None and key not in merged:
                merged[key] = value
    return {"record": merged}


def validate_record(state: dict) -> dict:
    """Check that every required field was found."""
    return {"missing": [f for f in REQUIRED_FIELDS if f not in state["record"]]}


def after_validation(state: dict) -> str:
    if not state["missing"]:
        return "complete"
    return "retry" if state["passes"] < MAX_PASSES else "incomplete"


def store_record(state: dict) -> dict:
    """Save the complete record."""
    return {"stored": True}


def flag_for_review(state: dict) -> dict:
    """Mark the record as incomplete and list what is missing."""
    return {"stored": False, "review_note": f"missing: {', '.join(state['missing'])}"}


builder = StateGraph(dict)
builder.add_node("split_document", split_document)
builder.add_node("extract_fields", extract_fields, retry=RetryPolicy(max_attempts=2))
builder.add_node("merge_fields", merge_fields)
builder.add_node("validate_record", validate_record)
builder.add_node("store_record", store_record)
builder.add_node("flag_for_review", flag_for_review)

builder.add_edge(START, "split_document")
builder.add_conditional_edges("split_document", fan_out, ["extract_fields"])
builder.add_edge("extract_fields", "merge_fields")
builder.add_edge("merge_fields", "validate_record")
builder.add_conditional_edges("validate_record", after_validation,
                              {"complete": "store_record", "retry": "split_document", "incomplete": "flag_for_review"})
builder.add_edge("store_record", END)
builder.add_edge("flag_for_review", END)

document_extractor = builder.compile()
