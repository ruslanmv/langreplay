"""The trip planner's workflow: a supervisor hands work to specialists, and they hand it back."""

from typing import Literal

from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import create_react_agent
from langgraph.types import Command

from .tools import search_flights, search_hotels

MODEL_NAME = "example-chat-model"
MAX_HANDOFFS = 6
SUPERVISOR_PROMPT = "Decide who works next: flights, hotels, writer. Answer finish when the plan is complete."
WRITER_PROMPT = "Write a day-by-day itinerary from the chosen flights and hotels."

llm = ChatOpenAI(model=MODEL_NAME)
flights_agent = create_react_agent(llm, tools=[search_flights])
hotels_agent = create_react_agent(llm, tools=[search_hotels])


def supervisor(state: dict) -> Command[Literal["flights", "hotels", "writer", "__end__"]]:
    """Choose the specialist that works next, or end the run."""
    if state.get("handoffs", 0) >= MAX_HANDOFFS:
        return Command(goto=END)
    choice = llm.invoke([("system", SUPERVISOR_PROMPT), *state["messages"]]).content.strip()
    return Command(goto=END if choice == "finish" else choice, update={"handoffs": state.get("handoffs", 0) + 1})


def flights(state: dict) -> Command[Literal["supervisor"]]:
    """Find flights, then report back to the supervisor."""
    result = flights_agent.invoke(state)
    return Command(goto="supervisor", update={"messages": result["messages"][-1:]})


def hotels(state: dict) -> Command[Literal["supervisor"]]:
    """Find hotels, then report back to the supervisor."""
    result = hotels_agent.invoke(state)
    return Command(goto="supervisor", update={"messages": result["messages"][-1:]})


def writer(state: dict) -> Command[Literal["supervisor"]]:
    """Write the itinerary, then report back to the supervisor."""
    reply = llm.invoke([("system", WRITER_PROMPT), *state["messages"]])
    return Command(goto="supervisor", update={"messages": [reply], "itinerary": reply.content})


builder = StateGraph(dict)
builder.add_node("supervisor", supervisor)
builder.add_node("flights", flights)
builder.add_node("hotels", hotels)
builder.add_node("writer", writer)
builder.add_edge(START, "supervisor")

trip_planner = builder.compile()
