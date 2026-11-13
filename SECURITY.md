# Security

## What LangReplay handles

Traces can hold customer text, account identifiers and tool results. LangReplay is built so that this data stays
where you put it:

- **Evidence is local.** Imported traces and replay runs live in `.langreplay/`, which writes its own
  `.gitignore` so it cannot be committed by accident.
- **Case files hold pointers.** A case names a trace id and a hash of the evidence, not the evidence.
- **Reports are masked by default.** E-mail addresses, IP addresses, long digit runs and key-like secrets are
  masked; add your own identifiers under `masking:`. `--reveal` shows values on your machine only.
- **No secrets in configuration.** `langreplay.yaml` names environment variables; it does not hold values, and
  LangReplay does not read `.env` files.
- **No production replays.** A target must declare its environment, and one declared as production is refused.
- **Connected repositories are only read.** Flow Studio reads Python source by its syntax tree. It never imports,
  installs or runs it, writes nothing into it, and removes secret-looking values from excerpts before showing
  them or sending them to a model you configured.
- **The web app is for this machine.** `langreplay ui` binds 127.0.0.1 and answers only requests addressed to
  127.0.0.1 or localhost. `--host` with any other address is refused, except inside the container image, whose
  port `make start` publishes on the host's 127.0.0.1 only. Publishing that port on another address would expose
  the app to your network: don't.

## What it cannot do for you

- **Side effects of your tools.** A replay runs your agent with its real tools. If a tool writes (sends an
  e-mail, issues a refund), it will write again. Replay only where that is safe.
- **Masking is pattern-based.** It reduces exposure; it is not a guarantee. Review a report before sharing it
  outside your team, and never paste `--reveal` output into an issue.
- **The `judge`, `command` and `python` hooks run code you configured.** Treat `langreplay.yaml` and case files
  from an untrusted source as code.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use the repository's private vulnerability reporting
(Security → Report a vulnerability) and include what you found and how to reproduce it.
