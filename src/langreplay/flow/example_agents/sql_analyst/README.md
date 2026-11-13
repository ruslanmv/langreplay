# SQL analyst: a model that calls tools in a loop

An invented agent that answers questions about a database. Pattern: **tool loop (ReAct)**. The model decides
which tool to call, the tools run, and the result goes back to the model until it has an answer. A check then
refuses any query that could change data.
