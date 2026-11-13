"""Flow Studio: discover an agent's workflow from its source, show it, and answer questions about it with evidence.

    repository.py   a read-only connection to a local checkout: name, branch, exact commit; never runs its code
    graph.py        WorkflowGraph, the framework-neutral, versioned model everything else reads
    discovery/      adapters that turn source into a WorkflowGraph (LangGraph first), by static analysis only
    context.py      the Workflow Context Engine: a bounded, masked bundle of facts and evidence for one scope
    architect.py    answers built from that bundle: by rules, or by a model you configure, with citations checked
    service.py      connect, discover, snapshots under .langreplay/flow/, and the views the UI, CLI and MCP share

What a graph says is what the source says. Runtime behaviour is a separate layer: without connected traces every
runtime field reads "not measured". See docs/flow-studio.md.
"""
