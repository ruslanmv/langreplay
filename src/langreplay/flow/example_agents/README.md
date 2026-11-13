# Example agents

Five invented LangGraph agents, one per common architecture. Flow Studio's gallery discovers them from these
files. LangReplay only reads them: LangGraph does not need to be installed, and nothing here is ever run.

| Folder | Pattern |
|---|---|
| `research_assistant` | plan and reflect: a critic sends the draft around again |
| `code_reviewer` | fan-out and fan-in, then a person approves |
| `sql_analyst` | a model that calls tools in a loop, then a safety check |
| `trip_planner` | a supervisor and its specialist agents |
| `document_extractor` | map and reduce, with a schema check and a retry |
