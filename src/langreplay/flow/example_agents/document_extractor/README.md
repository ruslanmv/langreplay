# Document extractor: split, extract in parallel, merge, validate

An invented agent that turns a long document into structured fields. Pattern: **map and reduce with validation**.
The document is split into sections, each section is processed on its own, the results are merged, and a schema
check sends incomplete results around again before they are stored.
