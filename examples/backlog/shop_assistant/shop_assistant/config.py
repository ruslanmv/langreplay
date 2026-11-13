"""Settings of the shop assistant."""

MODEL_NAME = "example-chat-model"
MIN_RELEVANCE = 0.2        # documents scoring below this are dropped; low on purpose (see README)
MAX_DOCUMENTS = 4
MAX_ATTEMPTS = 2           # how often the answer may be rewritten after a failed check
