# Code reviewer: parallel checks, then a person approves

An invented agent that reviews a pull request. Pattern: **fan-out and fan-in with human approval**. Three checks
run side by side on the same diff, their findings are merged into one review, and a person approves it before
it is posted.
