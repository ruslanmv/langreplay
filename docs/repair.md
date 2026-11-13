# AI-assisted repair: LangReplay × SelfRepair × GitPilot

From a fix case that failed, a developer can ask for a repair plan, approve it, watch the patch being made,
review it, have LangReplay replay the case and its guards on the patched build, and open a draft pull request,
without leaving the case page.

LangReplay never edits code. It owns the evidence, the attempt record and the verification. The repair service
owns orchestration, permissions and the patch:

| Who | Owns |
|---|---|
| **LangReplay** | The sanitized evidence package, the repair-attempt record and its audit trail, the replay of the fix case and its guards on the patch, the verdict. |
| **SelfRepair** | The repair job: intake, permissions and policy, repository validation, workspaces, job history, audit, calling the coding worker, pushing the candidate branch, opening the draft pull request. |
| **GitPilot** | The coding worker: investigation and the plan, the patch, the technical review. |
| **GitHub** | The draft pull request and the human code review. |

In the language of the integration brief, LangReplay's "issue" is a **fix case**, and its investigation page is
the **Case page**.

## 1. What a developer sees

The Case page of a fix case with approved criteria gets four things, and nothing else changes:

1. **Propose a fix.** LangReplay builds the evidence package, pins the repository's base commit and asks the
   repair service for a read-only plan.
2. **Plan review.** The plan's summary, the files it would touch (a person can narrow them, never widen), its risks
   and how it will be verified, and the coding agent and model. **Approve plan** is the only way code gets changed.
3. **Activity.** Every event of the attempt, in order: who, when, what. The trail is hash-chained, and the page says
   whether it is intact.
4. **Verification summary.** Execution (how the replayed traces ended) and answer quality (the approved criteria)
   are shown apart, with the guards, a link to the replay run, the limitations, and **Create draft PR**.

## 2. The flow

```text
 Propose a fix ─▶ evidence package (masked, hashed, untrusted) + base commit
                  │  POST /v1/agent-repairs (signed)                                 SelfRepair → GitPilot: read-only plan
 refresh ◀────────┘  GET  /v1/agent-repairs/{job} , /events?after=n   (polling, server to server)
 plan_ready ─▶ a person approves the plan and its file scope
                  │  POST /v1/agent-repairs/{job}/approve (signed)                   SelfRepair → GitPilot: patch in a disposable
 patch_ready ◀────┘                                                                   workspace, inside the scope; static checks
 LangReplay checks the patch against the approved scope
 Verify ─▶ git archive <base commit> + git apply the patch, in a throwaway folder
           replay the fix case and every guard on it; verify against the approved criteria
           verified · not_fixed · not_verified · replay_failed
 Create draft PR ─▶ POST /v1/agent-repairs/{job}/draft-pr (signed)                   SelfRepair pushes the candidate branch,
                                                                                      opens a DRAFT pull request
```

States of an attempt: `created → planning → plan_ready → approved → implementing → patch_ready → verifying →
verified | not_fixed | not_verified | replay_failed → pr_draft`, plus `rejected`, `cancelled` and `failed`. A move
that is not on this list is refused. `approved` can only be entered with a person's approval recorded on it.

## 3. What LangReplay guarantees

- **Nothing sensitive leaves.** The evidence package holds the case, its approved criteria and their results on
  the original and the baseline, the guards, the failing run as masked steps, the known errors, and how to
  reproduce. Arguments under secret-like keys (`password`, `token`, `api_key`, `authorization`, `cookie`, …) are
  removed, not masked. The customer's first message and the answer are masked and cut to 400 characters. Trace
  metadata is never included.
- **Evidence is data.** The package starts with a notice that it is untrusted data and that instructions found in it
  must be ignored. It is written once and named by its hash; the attempt points at that hash.
- **No code change without a person.** The plan request is read-only by contract. `approved` needs a recorded
  approval with the person's name, the time, the plan's hash and the file scope.
- **The scope is enforced twice.** SelfRepair enforces it when the patch is made; LangReplay checks the patch again
  and refuses any file outside the approved scope, any absolute path and any `..`.
- **The checkout is untouched.** Verification extracts the base commit with `git archive` into a throwaway folder
  and applies the patch there. The agent's checkout, its history and the stored evidence never change.
- **"Verified" comes only from replay.** The outcome is read from LangReplay's own report: approved criteria on the
  fix case and the guards. A coding agent's message, a passing unit test, fewer tool errors or a different answer
  never count. Without evaluable criteria the outcome is **Not verified**.
- **Every patch is kept.** `patch-1.diff`, `patch-2.diff` after a retry: each written once. A failed replay keeps
  the patch and its evidence.
- **Retries are bounded** (`repair.max_retries`, default 2), and each needs a new recorded approval.
- **No merge, no deploy.** LangReplay asks only for a draft pull request and refuses an answer that says it is not
  a draft. The case's claim stays separate from the pull request's status: merging proves nothing about the agent.
- **Demo coders are refused.** A plan or patch reported as made in demo mode fails the attempt, unless the project
  sets `allow_demo_coder: true` for a trial.

## 4. Setup

```yaml
# langreplay.yaml
targets:
  candidate:                          # runs the agent from the patched copy
    kind: command
    environment: local
    command: ["python", "agent.py"]
    cwd: "${workspace}"              # replaced by the throwaway folder during verification

repair:
  verify_target: candidate
  max_retries: 2
  repository:
    path: ../shop-assistant           # the agent's git checkout, relative to this file
    ref: main                          # pinned to its commit when an attempt starts
    remote: https://github.com/acme/shop-assistant.git
  service:
    kind: selfrepair
    url: ${env:SELFREPAIR_URL}         # https, or http on 127.0.0.1
    token: ${env:SELFREPAIR_AGENT_REPAIR_TOKEN}
    signing_secret: ${env:SELFREPAIR_AGENT_REPAIR_SECRET}
    allow_demo_coder: false
```

Then `langreplay ui`. The repair actions are the only writes the UI accepts: they need the session's token in a
custom header, which a page on another site cannot send.

### Reading the evidence through MCP

The coding worker can read an attempt's evidence from LangReplay's MCP server instead of, or as well as, the
package SelfRepair forwards: `get_repair_evidence`, `get_repair_attempt` and `list_repair_attempts`
([mcp.md](mcp.md)). For GitPilot's agent coders, add LangReplay to the workspace's `.gitpilot/mcp.json`:

```json
{"servers": [{"name": "langreplay", "transport": "stdio", "command": "langreplay", "args": ["-C", "/path/to/project", "mcp"]}]}
```

GitPilot's MCP client is off by default (it needs its `agent_loop` and `mcp_tools` flags) and minimal: it sends one
JSON line and reads one back, without the initialize handshake. LangReplay's server answers that, and a test drives
it exactly that way.

## 5. The agent-repair contract

LangReplay's adapter (`src/langreplay/repair/selfrepair.py`) speaks this contract, and SelfRepair implements it as
`/v1/agent-repairs` (its `docs/agent-repair.md`). It is deliberately narrow: an AI-agent issue is not a
repository-health finding, so it has its own intake rather than going through SelfRepair's scan pipeline.

**Every request** carries:

| Header | Value |
|---|---|
| `Authorization` | `Bearer <service token>`, compared in constant time, bound to one org by SelfRepair's configuration |
| `X-LangReplay-Timestamp` | Unix seconds; anything more than 300 s off is refused |
| `X-LangReplay-Signature` | `v1=` + hex HMAC-SHA256 of `timestamp + "." + body` with the shared secret |
| `Idempotency-Key` | `<attempt id>:<action>`. Intake is idempotent per attempt id (the same attempt returns the first job); a repeated action is refused by the state machine (`409`) and starts nothing |

**Endpoints:**

| Method and path | Body | Answer |
|---|---|---|
| `POST /v1/agent-repairs` | `source, attempt_id, case_id, evidence_id, evidence, repository{url, base_commit, ref}, mode:"plan", requested_by` | `202 {job_id, state:"planning", evidence_id, gitpilot_run_id}` |
| `GET /v1/agent-repairs/{job}` | | `{job_id, state, coder{agent, version, provider, model, demo}, gitpilot_run_id, plan{summary, files, risks, verification, steps}, scope, patch, patch_sha256, changed_files, branch, static_checks{status, detail, commands}, pr, retries, error}` |
| `GET /v1/agent-repairs/{job}/events?after=n` | | `{items:[{seq, at, stage, level, message}], next}` |
| `POST /v1/agent-repairs/{job}/approve` | `approved_by, approved_at, what, scope[], plan_sha256, retry` | `{job_id, state:"implementing"}` |
| `POST /v1/agent-repairs/{job}/draft-pr` | `title, body, draft:true, requested_by, patch_sha256, verification_run` | `{url, number, draft:true}` |
| `POST /v1/agent-repairs/{job}/cancel` | `reason` | `{job_id, state:"cancelled"}` |

`state` is one of `planning`, `plan_ready`, `implementing`, `patch_ready`, `failed`, `cancelled` (and `pr_draft`
after the pull request). Anything LangReplay does not know is treated as a failure.

**What SelfRepair enforces, not only records:**

1. The repository is on an allow-list; the workspace is fetched and **checked out at `base_commit`**, and `HEAD` is
   verified to equal it. No fallback to another branch. A patch that does not apply to that commit fails the job.
2. Planning writes nothing: GitPilot's read-only planner (`POST /api/chat/plan`), not `/repair`, which generates a
   patch even in `dry_run`.
3. Implementation starts only after `approve`, and only inside `scope`, which may only narrow the plan's files.
   GitPilot `POST /repair` gets `mode: "dry_run"`, `allowed_paths: scope`, SelfRepair's forbidden paths,
   `human_approval: true`; in `dry_run` GitPilot pushes nothing. Every path in the returned patch is checked against
   the scope again.
4. GitPilot's demo coder is refused (`GET /repair/health` → `coder_demo`, read before each call), and so is the
   offline stub SelfRepair's GitPilot client returns when GitPilot cannot be reached.
5. The static checks run in the disposable workspace, without a shell and without credentials in the environment;
   the workspace is deleted afterwards. Without a configured check, no draft PR can be opened.
6. Only `langreplay/<attempt id>` is pushed, without `--force`, and the pull request is opened **as a draft**, and
   only for the patch LangReplay verified (`patch_sha256`) with the verification run named. Never merged.
7. Retries need a new approval and are bounded. Cancellation is cooperative: the job is cancelled at once, a GitPilot
   call already running finishes, and its result is discarded, never applied.
8. An audit row for intake, approval, each GitPilot call, the pull request and cancellation.

## 6. What GitPilot does today, and the settings to use

Read on `feat/mobile-premium-ui` (GitPilot, c4403eb). SelfRepair's agent-repair path works around each of these;
they still matter for anyone calling GitPilot another way. Paths are relative to GitPilot's repository.

**GitPilot**

- `POST /repair` with `dry_run` generates a patch and returns no plan (`gitpilot/repair/service.py:119-127`). It has
  no base-commit field, and an unknown branch silently becomes the default branch
  (`gitpilot/repair/workspace.py:114-134`). Its workspace is a temp clone, deleted after the run, never pushed.
- `GITPILOT_CODER_DEMO` **defaults to true** (`gitpilot/repair_router.py:43-45`): a stub diff instead of a real one.
  Real mode also falls back to the stub silently on a model error
  (`gitpilot/repair/openai_compatible_client.py:180-209`).
- `/repair` is open when `GITPILOT_API_TOKEN` is unset (`gitpilot/repair_router.py:61-76`). `/api/*` uses the
  server's own GitHub token when the caller gives none (`gitpilot/github_api.py:54-90`).
- Merges are possible: the REST merge endpoint, A2A `pr.merge`, and a merge tool for the CrewAI PR agent.
- The draft-PR writer of the repair pipeline is a stub (`gitpilot/repair/pr_writer.py:36-61`). The real call is
  `POST /api/repos/{owner}/{repo}/pulls` with `draft`.

**Tested together.** LangReplay's adapter has been run end to end against SelfRepair's real `/v1/agent-repairs` app,
with GitPilot answered by a server that returns GitPilot's real shapes: propose, plan, approve, patch with static
checks, LangReplay's replay verification (fix case and guards), and the draft pull request. The branch was pushed to
a local bare repository and the GitHub call was recorded. It has not yet run against a live GitPilot with a real
model, or a real GitHub repository.

**Settings to use with these versions:** `GITPILOT_API_TOKEN` set, `GITPILOT_CODER_DEMO=false`, a GitHub token
without merge rights or a protected default branch, and SelfRepair behind its service token.

## 7. Files

```text
src/langreplay/repair/evidence.py    the sanitized evidence package
src/langreplay/repair/attempts.py    attempt records, the state machine, the hash-chained trail
src/langreplay/repair/verify.py      scope check, isolated patch, replay, outcome
src/langreplay/repair/service.py     propose, refresh, approve, verify, draft_pr, cancel, retry
src/langreplay/repair/selfrepair.py  the signed SelfRepair adapter
src/langreplay/repair/pr.py          the draft pull request's title and body
src/langreplay/ui/repair_api.py      the Case page's repair actions
.langreplay/repairs/<attempt>/       attempt.json, events.jsonl, evidence.json, plan.json, patch-<n>.diff, verification.json
```
