# Roadmap

What exists is in the README. This is what does not exist yet, in the order planned. Nothing here is promised.

| Next | What | Done when |
|---|---|---|
| Tool probe | Retest a failed tool call alone over MCP: read-only allow-list, one approval, masked arguments, never production. | A cause reaches `isolated` from a recorded experiment. |
| Troubleshooting record | Rules that name where a failed run broke (model gateway, tool server, retrieval, network, the agent) and what it was not, with a generic rule pack: model timeout, rate limit, invalid arguments, tool-call limit, tool error. | A failed candidate shows a cause with its evidence, without a model. |
| Flow Studio, runtime evidence | Built: recorded executions on the discovered workflow ([flow-studio.md](flow-studio.md) §4). Next: cost, scores, the build a trace ran on. | A step shows what it cost and how it was rated. |
| Flow Studio, experiments | Draft changes to a workflow, a baseline against a candidate, replay and a report. | A proposed check is tested on a candidate and reported with what is not verified. |
| Build history | The same cases over several builds: replies, hand-offs, failures and criteria side by side. | One table answers "which build was best, measured how". |
| Web UI, actions | The read-only UI is built (`langreplay ui`). Next: the New case and New replay wizards, approving, Settings, Inbox, Troubleshooting, then the AI coder column ([ui/DESIGN.md](ui/DESIGN.md)). | A failure goes from Inbox to Fixed without the terminal. |
| MCP over HTTP | The MCP server's tools at `/mcp` of the local web app, with write calls approved in the UI. | An MCP client connects over HTTP with the local token. |
| Cited answers | A bring-your-own-model assistant whose every sentence carries an anchor the checker verified. | A report with a broken citation is refused. |
| Reviews | Import human ratings as signals for which traces to turn into cases. | `list` shows which imported traces were rated badly. |
| More sources | A plugin entry point; adapters for other trace stores. | A source ships as its own package. |

## Not planned

- A tracing SDK or a trace store. LangReplay reads from one.
- Prompt management, or a playground for single model calls.
- A hosted service.
- Changing anyone's code or prompts automatically.
- A verdict from an LLM judge alone.
- Replaying against production.
