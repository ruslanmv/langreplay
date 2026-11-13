# Example agent: a shop assistant built with LangGraph

A small, invented e-commerce assistant, used by `Explore demo` in Flow Studio and by LangReplay's tests. LangReplay
only **reads** these files; it never runs them, so LangGraph does not need to be installed.

The assistant answers questions about a shop's policies and orders:

    customer message -> classify intent -> retrieve policies | look up the order | escalate
                     -> write the answer -> check the answer -> send, retry, or escalate

It has one deliberate weakness, for the demo: `retrieve_policies` keeps documents down to a low relevance score
(`MIN_RELEVANCE` in `config.py`), and `write_answer` does not check whether any document was found.
