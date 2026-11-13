"""The shop assistant's workflow."""

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from . import nodes
from .state import ShopState

builder = StateGraph(ShopState)
builder.add_node("classify_intent", nodes.classify_intent)
builder.add_node("retrieve_policies", nodes.retrieve_policies)
builder.add_node("look_up_order", nodes.look_up_order)
builder.add_node("write_answer", nodes.write_answer)
builder.add_node("check_answer", nodes.check_answer)
builder.add_node("escalate", nodes.escalate)

builder.add_edge(START, "classify_intent")
builder.add_conditional_edges(
    "classify_intent",
    nodes.route_by_intent,
    {"policy": "retrieve_policies", "order": "look_up_order", "other": "escalate"},
)
builder.add_edge("retrieve_policies", "write_answer")
builder.add_edge("look_up_order", "write_answer")
builder.add_edge("write_answer", "check_answer")
builder.add_conditional_edges("check_answer", nodes.after_check)
builder.add_edge("escalate", END)

shop_assistant = builder.compile(checkpointer=MemorySaver())
