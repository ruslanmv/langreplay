"""The code reviewer's workflow: three checks side by side, one review, a person's approval."""

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from . import nodes

builder = StateGraph(dict)
builder.add_node("load_diff", nodes.load_diff)
builder.add_node("check_style", nodes.check_style)
builder.add_node("check_security", nodes.check_security)
builder.add_node("check_tests", nodes.check_tests)
builder.add_node("merge_findings", nodes.merge_findings)
builder.add_node("approve_review", nodes.approve_review)
builder.add_node("post_review", nodes.post_review)

builder.add_edge(START, "load_diff")
builder.add_edge("load_diff", "check_style")
builder.add_edge("load_diff", "check_security")
builder.add_edge("load_diff", "check_tests")
builder.add_edge(["check_style", "check_security", "check_tests"], "merge_findings")
builder.add_edge("merge_findings", "approve_review")
builder.add_conditional_edges("approve_review", nodes.after_approval, {"post": "post_review", "discard": END})
builder.add_edge("post_review", END)

code_reviewer = builder.compile(checkpointer=MemorySaver())
