"""The research assistant's workflow: plan -> gather -> draft -> critique, and around again."""

from langgraph.graph import END, START, StateGraph

from . import nodes

builder = StateGraph(dict)
builder.add_node("plan_queries", nodes.plan_queries)
builder.add_node("gather_sources", nodes.gather_sources)
builder.add_node("write_draft", nodes.write_draft)
builder.add_node("critique_draft", nodes.critique_draft)
builder.add_node("publish_report", nodes.publish_report)

builder.add_edge(START, "plan_queries")
builder.add_edge("plan_queries", "gather_sources")
builder.add_edge("gather_sources", "write_draft")
builder.add_edge("write_draft", "critique_draft")
builder.add_conditional_edges("critique_draft", nodes.after_critique)
builder.add_edge("publish_report", END)

research_assistant = builder.compile()
