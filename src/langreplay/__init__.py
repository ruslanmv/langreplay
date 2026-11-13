"""LangReplay: from production failure to verified fix.

Replay a real agent failure against a new build, compare the two executions step by step, and say only what was
measured: which approved criteria passed, on which build, with which guards still green.
"""

__version__ = "0.1.0"
