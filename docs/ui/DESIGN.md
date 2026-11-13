# LangReplay UI (design)

Status: design only. Nothing here is built. A static mock-up is in [mockup.html](mockup.html): Case, Run,
Builds, Troubleshooting (index and record), Documentation, the account menu, the Settings dialog and the AI
coder column. Open it in a browser; `mockup.html#settings` opens Settings. All data in it is invented.

Environments: this project replays against two, **local** (the developer's machine) and **develop** (the shared
development deployment). Production is never a target; the kernel refuses one.

The goal: a local web app, started with `langreplay ui`, that makes the path from a production failure to a
verified fix readable at a glance, and never shows more certainty than was measured.

## 1. What the UI is for

One sentence per screen, in the order a problem travels:

| The person asks | Screen |
|---|---|
| Which production runs went wrong, and which of them do we already handle? | **Inbox** |
| What exactly failed here, what does correct mean, and is it fixed on this build? | **Case** |
| What did this replay run show, across all cases? | **Run** |
| Is this build better than the last one, measured how? | **Runs** (history) |
| Is the target running the code I think it is? Which builds were measured? | **Builds** |
| Why did a run break, where, and is it still broken? | **Troubleshooting** |
| How does this work, and what does this error mean? | **Documentation** |
| Why did this happen? Change the code so it does not. | **AI coder** (the chat column) |

The screen has three columns: the sidebar, the page, and the AI coder's chat column, which stays open beside
every page and knows what that page shows.

```text
┌ sidebar ──┬ page ─────────────────────────────────────────────┬ AI coder ───────────────┐
│ Work      │ Case, Run, Builds, Troubleshooting, Documentation │ Ask │ Code    context:  │
│ System    │                                                   │ this case, this run     │
│           │                                                   │                         │
│ Docs      │                                                   │ conversation            │
│ account   │                                                   │ [ Ask or ask for a fix ]│
└───────────┴───────────────────────────────────────────────────┴─────────────────────────┘
```

The sidebar holds the work at the top, the system below it, and help and the person at the bottom, as ChatGPT
does:

```text
┌──────────────────────────┐
│ LangReplay               │
│ shop-assistant ▾  local  │   project switcher: the recent project folders
│                          │
│ WORK                     │
│   Inbox               2  │   traces with a signal and no case yet
│   Cases              14  │
│   Runs               27  │
│ SYSTEM                   │
│   Builds              ●  │   ● a target runs a build that differs from its checkout
│   Troubleshooting     3  │   runs with failures nobody has analysed
│                          │
│ ──────────────────────── │
│ ● source  ● develop      │   connection status, one line
│   Documentation          │
│ (JO) jordan         ⋯    │   the account: Settings, theme, shortcuts, help
└──────────────────────────┘
```

The AI coder is a column, not a page (3.5). Settings is a dialog opened from the account menu, not a page.

## 2. Principles

1. **The case is the unit.** One page holds everything about one failure: the evidence, the criteria, the
   comparison, the claim, the history of proofs. No hopping between a run page, a trace panel and a report.
2. **The ladder is the progress bar.** Suggested → Cited → Reproduced → Isolated → Fixed → Guarded is drawn on
   every case, and the first level not reached names the next action ("no baseline run: replay the unfixed
   build").
3. **Three things, always apart, always in the same order:** Behaviour (what changed), Reliability (did it run),
   Quality (do approved criteria pass). They never share a number, a colour or a chart axis.
4. **Changed is neutral.** A change is drawn in a neutral colour. Green and red belong to criteria and guards
   only, because only those were judged.
5. **"Not evaluated" is a designed state.** A dashed chip with the reason, never a blank, a zero or a grey dash.
6. **Measured and said look different.** Facts computed from files sit on the page surface. Anything a model
   wrote sits in a tinted, labelled container, and each sentence shows whether its anchor was verified.
7. **Every action shows its command.** Replay, verify and approve each have a "Copy command" beside them. What
   the UI does is exactly what CI does.
8. **Masked by default.** Values are masked everywhere. Reveal is a deliberate, per-value, local action.
9. **Everything has an address.** Filters, the selected step, the two runs being compared: all in the URL.
10. **Fast, quiet, keyboard-first.** Tables are the interface. `⌘K` finds anything; `j` / `k` move through steps;
    `f` jumps to the first divergence.

## 3. Screens

### 3.1 Inbox

The imported traces that carry a signal: a bad review, an error, an unexpected hand-off.

```text
┌ Inbox ───────────────────────────────────────────────────────────────────────────────────────────┐
│ [ Import: paste a trace id or drop a file ]            Signal ▾  Outcome ▾  Case ▾   ⌘K          │
├──────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Signal            Trace        Ended                 Input (masked)            Case              │
│ ● review 1/5      7f3a9c0e…    replied               "How do I return the …"   — [Make fix case] │
│ ● run failed      b21d44aa…    failed · timeout      "Where is my parcel…"     — [Make fix case] │
│ ○ no signal       c90e1f02…    handed off · damaged  "My book arrived…"        guard · holds     │
└──────────────────────────────────────────────────────────────────────────────────────────────────┘
```

- A row opens the trace as steps in a side panel (the same step view the Case page uses).
- **Make fix case** and **Make guard** write `cases/<id>/case.yaml` and open the Case page. A guard arrives with
  criteria proposed from what the run did, all unapproved.
- Not a trace explorer: no charts, no search over thousands of traces. "Open in the trace store" links out.

### 3.2 Case (the main screen)

```text
┌ Cases / ebook-return-wrong-format ───────────────────────── original ⇄ candidate: run … ▾ ────────┐
│ Printed-book return steps for an e-book   [fix]                        [Replay ▸] [Copy command]  │
│                                                                                                   │
│ ●────────●────────●────────○┄┄┄┄┄┄┄●────────●                                                     │
│ Suggested Cited  Reproduced Isolated Fixed   Guarded                                              │
│ cause     2/2    baseline   no probe 4/4     41/41                                                │
│ written   anchors failed c1  ran     criteria guards                                              │
│                                                                                                   │
│ Behaviour: changed (answer, flow)   Reliability: ran to the end   Quality: 4 of 4 approved pass   │
├───────────────────────────────────────────────────────┬───────────────────────────────────────────┤
│ Steps │ Answer │ Raw               3 same · 2 changed │ Criteria              orig  base  cand    │
│ [Jump to first divergence]         2 added · 1 unsure │ c1 tool_called        fail  fail  pass    │
│                                                       │ c2 retrieved_contains fail  fail  pass    │
│ ORIGINAL                  │  │ CANDIDATE              │ c3 contains           fail  fail  pass    │
│ receive                   │ =│ receive                │ c4 outcome_is         pass  pass  pass    │
│                           │ +│ turn → get_order  ◀    │ approved by jordan · 2026-01-15           │
│                           │ +│ get_order {…}          ├───────────────────────────────────────────┤
│ turn → search_policies    │ ~│ turn → search_policies │ Cause                               Cited │
│ search_policies {query}   │ ~│ search_policies {query,│ The policies were searched before the…    │
│   → pol-11 Printed books  │  │   format} → pol-12     │ ✓ step:tool/get_order#absent              │
│ turn: "Here is how…"      │ ?│ turn: "Here is how…"   │ ✓ step:retrieval/search_policies#1        │
│ send                      │ =│ send                   ├───────────────────────────────────────────┤
│                           │  │                        │ Proofs                                    │
│                           │  │                        │ git:4c1e9a2 model=m2   Guarded   today    │
│                           │  │                        │ git:9d07b11 model=m1   Reproduced  Mon    │
└───────────────────────────────────────────────────────┴───────────────────────────────────────────┘
```

**Header.** The title, the role, and which two runs are compared. The original is fixed; the other side is any
run that replayed this case (default: the latest candidate). Choosing an earlier candidate or the baseline
compares against that one instead.

**Ladder strip.** Six nodes. A reached level is filled and says what proved it; a level not reached is hollow
and says what is missing, as a link to the action. A level that could not be measured (no probe exists yet) is
dashed.

**Three statements.** One line each for Behaviour, Reliability, Quality. When a tool answered differently for
the same arguments, a quiet banner sits here: "1 tool answered differently for the same arguments: this change
may come from the data, not the build."

**Left: the comparison.**

- *Steps*: two columns aligned by structure with a centre mark (`=` same, `~` changed, `+` added, `-` removed,
  `?` matched without confidence). Same rows collapse into "3 same steps". The first divergence is focused on
  load. A changed call expands to its argument and result diff, field by field. Each row states its match
  confidence in words when it is not exact.
- *Answer*: both answers word by word, no model.
- *Raw*: each side's recorded input and output, masked, with per-value reveal.

**Right: the claim.**

- *Criteria*: one row per criterion with three results side by side (original, baseline, candidate). Proposed
  criteria are listed under a divider with **Approve**; approving shows the exact change to `case.yaml` before
  writing it. A judged criterion carries a "judged" tag and sits apart.
- *Cause*: the written statement and its anchors, each with a check or a cross and, on click, the step it points
  at highlighted in the comparison.
- *Proofs*: the history from `proofs.yaml`, newest first: build, level, date. A build whose proof is lower than
  the previous one is marked.

**Guard cases** use the same page. The ladder strip is replaced by one state (holds, regressed, not evaluated)
and the reason.

### 3.3 Run

The result of one replay, the same content as `langreplay verify`.

```text
┌ Runs / 20260115-101500 ──────────── target develop · git:4c1e9a2 model=m2 · candidate ───────────┐
│ 2 fixes verified. 7 cases have no approved criteria, so quality is not established for them.     │
│                                                                                                  │
│ RAN 15            BEHAVIOUR 9 changed        CRITERIA                    GUARDS                  │
│ replied 8         routing 3 · answer 6       passed 6 · failed 2         41 of 41 still pass     │
│ handed off 5      flow 7 · unchanged 4       not evaluated 7                                     │
│ failed to run 2   tool data differed 2                                                           │
├──────────────────────────────────────────────────────────────────────────────────────────────────┤
│ All 15 │ Fixed 2 │ Failing 2 │ Regressed 0 │ No criteria 7 │ Failed to run 2                     │
│ Case                         Role   Claim            Behaviour        Criteria        Ended      │
│ ebook-return-wrong-format    fix    Fixed · Guarded  answer, flow     4/4             replied    │
│ invoice-total-rounding       fix    Reproduced       flow             1/2 · c2 fails  replied    │
│ delivery-time-answer         guard  Holds            flow             3/3             replied    │
└──────────────────────────────────────────────────────────────────────────────────────────────────┘
```

- The sentence at the top is the report's conclusion, built from the counts.
- While a replay is going on, rows fill in as traces finish, and the header shows progress.
- A trace that failed to run opens its **Troubleshooting record** (3.7): the failing step, the error, where it
  sits, and what it is not.
- **Export**: the report as Markdown, JSON, or one self-contained HTML file to attach to a pull request.

### 3.4 Runs (history)

Every run, newest first, with target, environment, build and the four count groups. When the list is scoped to
runs that replayed the same cases, a chart appears above it.

- The chart has two panels that never share an axis: **Claims** (cases Fixed, Guarded, failing, regressed per
  run) and **Reliability** (failed to run per run). Reply volume is shown as a number, not as a trend to chase.
- **Compare** two runs: which cases moved, in which direction, and whether the two runs are comparable at all
  (same cases, same criteria versions). If they are not, the panel says why instead of drawing deltas.

### 3.5 The AI coder (a chat column)

A chat column on the right of every screen, about 380 px wide, that can be collapsed to a strip (`Ctrl J`) and
widened by dragging. It is where the developer asks why something happened and asks for the change that fixes
it.

```text
┌ AI coder ───────────────── Ask │ Code ── × ┐
│ Context  [case ebook-return…] [run 2026…] +│
│          [repo ../shop-assistant @ 4c1e9a2]│
│                                            │
│ Measured: Fixed · Guarded on git:4c1e9a2;  │   facts first, no model
│ first divergence: get_order (added)        │
│                                            │
│ You  Why did the original give the steps   │
│      for a printed book?                   │
│ AI   The first search carried no format    │
│      [✓ step:retrieval/search_policies#1]  │
│      and the order was never read          │
│      [✓ step:tool/get_order#absent].       │
│      2 of 2 anchors verified               │
│                                            │
│ You  Read the order first and pass its     │
│      format to search_policies.            │
│ AI ┌ Proposed change · 2 files · +14 −3 ┐  │
│    │ agent/tools.py          +9  −1     │  │
│    │ prompts/assistant.md    +5  −2     │  │
│    │ in worktree lr/ebook-return-wron…  │  │
│    │ [View diff] [Apply to my checkout] │  │
│    └────────────────────────────────────┘  │
│    Next: Rebuild local · Replay case ·     │
│    Verify. Not verified yet.               │
│                                            │
│ [ Ask about this case or ask for a fix ] ▸ │
│  model: your own · never commits or pushes │
└────────────────────────────────────────────┘
```

**Two modes**, switched at the top:

- **Ask** reads only. It answers from the evidence on the page and the agent's code at the commit that ran.
  Every sentence carries anchor chips; a chip is checked by code (green when the anchor resolves, red when it
  does not), and an answer with a broken anchor is flagged as a whole.
- **Code** may also propose a change to the agent's repository. It works in a separate git worktree on its own
  branch (`lr/<case id>`), never in the developer's checkout. A proposal is a card with the files, the line
  counts and **View diff**; **Apply to my checkout** copies the change into the developer's checkout as
  uncommitted changes, after one click that shows exactly what will change.

**Context** is explicit. The column picks up what the page shows (the case, the run, the troubleshooting record,
the build) as chips; the developer can remove a chip or add one (another case, a file of the repository). What
the AI coder may read is exactly the chips plus the repository at the commit named in the context.

**After a change**, the column offers the next steps as buttons: **Rebuild** the target (Builds), **Replay this
case**, **Verify**. The answer to "did it work?" comes from the ladder on the Case page, never from the AI coder.
Each proposal remembers the case's level when it was made; after a verify the card shows whether the level moved.

**What it never does**: commit, push, deploy, start a replay by itself, approve a criterion or edit a case file.
It may draft a criterion; a person approves it in the Case page.

**Hand-off** to another coding agent: **Copy as a brief** writes the case as a masked prompt (what failed, the
approved criteria, the first divergence, the cited cause, the files involved) for any coding agent the
developer prefers.

**Threads** are kept per case, so reopening a case shows its conversation. A thread list sits behind the
column's header menu. Threads are stored locally, in `.langreplay/threads/`, never in git.

**The model is the developer's own**: a provider and model chosen in Settings → AI coder, with the key read from
an environment variable. With none configured, the column shows the measured facts and how to add a model.

### 3.6 Builds

A replay measures whatever the target is running, which is not always what the developer just changed: a build
that did not restart, yesterday's deploy to develop. Builds answers "what is each target running now?" and
"which builds have been measured, with what result?".

```text
┌ Builds ─────────────────────────────────────────────────────────────────────── [Check all targets] ┐
│ TARGETS NOW                                                                                        │
│ Target   Env       Running now           Checkout                    Match              Health     │
│ local    local     git:b7730d1 /version  main @ 4c1e9a2 · 2 changed  differs: not       ok 38 ms   │
│                                                                      rebuilt  [Rebuild]            │
│ develop  develop   git:4c1e9a2 /version  main @ 4c1e9a2              matches            ok 182 ms  │
│                                                                                                    │
│ ▸ Rebuild local · make dev-up · running 0:23            [View log] [Stop]                          │
│   waiting for http://127.0.0.1:8000/health …                                                       │
├────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ BUILDS MEASURED                                             sorted by last measured                │
│ Build                    Branch            Last      Runs  Fixes verified  Failing  Guards   Broke │
│ git:4c1e9a2 model=m2     main              today        3               2        2  41/41       2  │
│ git:b7730d1 model=m2     fix/order-format  yesterday    2               1        3  1 regressed 0  │
│ git:9d07b11 model=m1     main              Mon          4               0        4  41/41       5  │
└────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

**Targets now.** One row per target in `langreplay.yaml`:

- *Running now* comes from the target itself when it says: an optional `version:` on the target (a URL and the
  path of the commit in its answer, or a command). Without one the cell says **not reported**, dashed, with how
  to add it. LangReplay never guesses what a target runs.
- *Checkout* is the repository the target is built from (`repo:` on the target): branch, commit, uncommitted
  files.
- *Match*: **matches**, **differs** (and how: "not rebuilt since your last commit", "develop runs an older
  commit"), or **unknown**. Uncommitted files make even a matching commit uncertain, and the cell says so.
- *Health*: an optional `health:` URL, its last answer and latency.
- A replay started on a target that differs shows the mismatch before it starts, and the run records the build
  the target reported, not the checkout's.

**Rebuild** exists only for a target with a `build:` command in `langreplay.yaml` (for example
`make dev-up`). It runs that command on this machine, streams its output, waits for `health:` to answer, and
checks `version:` again. LangReplay builds nothing it was not told to build, and never pulls, switches branches
or deploys.

**Builds measured.** One row per build fingerprint a run recorded (commit, uncommitted marker, labels such as
the model): branch, when it was last measured, how many runs, fix cases verified and still failing, guards, and
traces that failed to run. A row opens the build: its runs, the proofs that name it, and **Compare with…**
another build, which lists the cases that moved up or down the ladder and the guards that changed state. Two
builds that were not measured on the same cases and criteria are said to be not comparable. No row is labelled
"best"; the table sorts by whatever column the person chooses, and the sort is shown.

### 3.7 Troubleshooting

A trace that failed to run is not a decision of the agent and never counts as a wrong answer. Troubleshooting
is where those go: runs that broke, and tool errors the agent got past.

Three tabs over the same records:

| Tab | One row per | Columns |
|---|---|---|
| **By run** (default) | run with failures | target and build, failed to run, tool errors, affected traces, causes verified / unverified, last analysed; "needs attention" first |
| **By signature** | tool + error class, across runs | calls, traces, runs, environments, first and last seen; **Export** masked Markdown or CSV for the team that owns the tool |
| **Failed traces** | trace that failed to run | run, case, failing step, error class, where it sits, cause status |

Error classes are generic: timeout, rate limited, refused, invalid arguments, not found, backend error,
unreachable, and the model's own (timed out, refused the request, context too long). Filters (target, tool,
error class, cause status, date) and the search live in the URL. A run opens inline to its affected traces;
a trace opens its record.

**The record** of one failed trace:

```text
┌ Troubleshooting / Run 20260115-101500 / Trace b21d44aa…               [← Previous] 1 of 2 [Next →] ┐
│ Tool call timed out · track_shipment                                                               │
│ [tool timed out] [confidence high · rule tool-timeout] [where: the tool server] [not verified]     │
│                                         [Retest the tool…] [Retry this trace] [Ask] [Copy for team]│
│                                                                                                    │
│ Step track_shipment (call 2 of 3) · Error timeout · "no answer in 15 s" · Args {parcel: <parcel>}  │
│ Limits 15 s per call, 2 tries (from the trace) · Case tracking-timeout · Same signature: 2 runs    │
│                                                                                                    │
│ What it is not: not a decision of the agent (no hand-off ran) · not the model (its last turn took  │
│ 1.2 s) · not the network to the target (the target answered)                                       │
├───────────────────────────────────────────────────────┬────────────────────────────────────────────┤
│ What happened                                         │ Retest plan                needs approval  │
│ +0.0 s   request accepted                      trace  │ 1 call · track_shipment · original args    │
│ +0.1 s   turn asks track_shipment              trace  │ on develop · read-only allow-list · no     │
│ +15.2 s  attempt 1: no answer             target log  │ retries                                    │
│ +30.4 s  track_shipment: ReadTimeout           trace  │ answers → the tool was not the cause       │
│ +30.5 s  run ended: failed                     trace  │ times out again → cause verified           │
└───────────────────────────────────────────────────────┴────────────────────────────────────────────┘
```

- **Rules decide, never a model.** The headline, the layer (the model's gateway, a tool server, retrieval, the
  network, the target, the agent's own code) and the confidence come from a rule pack, and the rule is named.
- **What it is not** is stated as plainly as what it is, each line with the fact behind it.
- **What happened** is a timeline from the trace's steps, joined with the target's own log lines when the target
  has a `logs:` command (it prints the lines for a time window). Each line says where it was read.
- **Retest the tool** is the probe (U4): a plan of one call per signature with the original arguments, masked,
  only tools on a read-only allow-list, never production, run after one approval. "Answers alone" means the
  tool was not the cause; "same failure" verifies the cause and raises the case to **Isolated**.
- **Retry this trace** starts a new run of only the failed traces, linked to this run. **Copy for the team**
  writes the record as masked Markdown. **Ask** puts this record into the AI coder's context.
- A record has versions: reading the evidence again writes a new version when the facts changed, and keeps the
  old one.

### 3.8 Documentation

At the bottom of the sidebar, above the account. The docs that ship with the installed version, readable
offline.

- The same pages as the repository's `docs/`, rendered: Getting started, Workflows, Concepts, Case files,
  Adapters, Roadmap, and **Troubleshooting guides**: one page per error the UI can show (target unreachable,
  the source rejected the keys, steps not recorded, production target refused, evidence changed).
- Left: the table of contents. Top: search over every page, local and lexical, no model.
- **Workflows** draws the path Import → Replay → Compare → State the fix → Verify, each step with its screen, its
  command and the file it writes.
- **Contextual help**: every screen has a `?` in its header that opens the matching section in a side panel
  without leaving the page, and every error state links its guide.
- **What's new**: the changelog of the installed version. A link to the online docs goes to the same version.
- Later, optional: **Ask the docs** with the person's own model, answering only from the pages and citing them.

### 3.9 Account and Settings (as in ChatGPT)

**The account block** sits at the very bottom of the sidebar: initials, name, and where the identity comes from.
Locally there is no login; the name is the one written as `approved_by` when the person approves a criterion,
read from `git config user.name` until changed. A click opens a menu upward:

```text
┌──────────────────────────────────┐
│ jordan                           │
│ jordan@example.org · git config  │
├──────────────────────────────────┤
│ ⚙  Settings               Ctrl , │
│ ◐  Theme                System ▸ │
│ ⌨  Keyboard shortcuts          ? │
│ ▤  Documentation                 │
│ ✦  What's new              0.1.0 │
├──────────────────────────────────┤
│ ⚑  Report an issue             ↗ │
└──────────────────────────────────┘
```

A shared, hosted deployment (not planned; see the roadmap) would add the team, switching project and Sign out
here, without moving anything else.

**Settings** is a dialog over the current page, as in ChatGPT: about 860 × 600, a list of sections on the left,
the section on the right, Esc or × closes it, `Ctrl ,` opens it, and the URL carries the section
(`#settings/targets`) so a section can be linked from an error message.

| Section | What it holds | Saved to |
|---|---|---|
| General | Theme (System, Dark, Light), density, times (relative or absolute, local or UTC), open a case at the first divergence, show proposed criteria | personal |
| Profile | The name written as `approved_by`; the e-mail address, shown and never written to a case file | personal |
| Project | Project folder, `langreplay.yaml`, cases folder, store size; Clear runs older than… (shows the count and size, then asks) | project, store |
| Trace source | Kind, host, which environment variables hold the keys and whether they are set, never their values; Test connection | project |
| Targets | Per target: environment, URL or command, `version:`, `health:`, `build:`, `logs:`; Test; a production environment is refused with its message | project |
| AI coder | Provider (OllaBridge when found on this machine, or another OpenAI-compatible endpoint), model, the environment variable that holds the key and whether it is set; the repository it may change and where it writes (a separate worktree); Ask only, or Ask and Code; Test. Off by default | project |
| Masking | The rules, with a live preview on a pasted sample | project |
| Outcomes and steps | Outcome rules and step kinds, with a tester: pick a trace, see which rule decided and how each step was classified | project |
| MCP | LangReplay as a server: on or off, its address, each tool on or off, which write tools ask first, the client snippet, the last calls. The agent's MCP servers per environment, their tools and the read-only allow-list | project |
| Keyboard shortcuts | The list | personal |
| About | Version, licence, the kernel and UI versions, links | — |

Rules the dialog keeps:

- **Personal and project settings are kept apart.** Personal ones apply at once and are saved for this person
  only (`~/.config/langreplay/ui.json`; `%APPDATA%\langreplay\ui.json` on Windows), never in git. Project
  ones change `langreplay.yaml`, which the whole team shares, so the section shows the exact change and writes
  it only on **Save**, keeping the file's comments.
- **No field for a secret.** Where a key is needed the dialog takes the name of an environment variable and
  shows only whether it is set.
- **Who approves is always visible.** The approve dialog says "Approve as jordan (Settings → Profile)".

### 3.10 New case (a wizard)

Opens from the Inbox (**Make fix case**, **Make guard**), from a row of a Run, from a Troubleshooting record, or
with **New case** on Cases. A dialog with five steps: the steps on the left, the current step on the right, and
**Preview case.yaml** always one click away. Nothing is written until **Create**.

```text
┌ New case ────────────────────────────────────────────────────────────────────────── × ┐
│ ✓ 1 Evidence     │ Criteria                                     evaluated on the      │
│ ✓ 2 What it is   │                                              original, live        │
│ ● 3 Criteria     │ c1  calls [get_order ▾] before [search_policies ▾]    fails ✓      │
│ ○ 4 Cause        │ c2  [search_policies ▾] must return "E-books"         fails ✓      │
│ ○ 5 Review       │ c3  must end [replied ▾]                              passes ⚠     │
│                  │     passes on the original: it does not describe the failure       │
│ fix · trace      │ [+ Add a criterion ▾]   [Draft from the review with the AI coder]  │
│ 7f3a9c0e…        │                                                                    │
│ review: "Wrong   │ 2 of 3 criteria fail on the original: the case can reach Fixed.    │
│ format…"         │                                        [Back] [Preview] [Next ▸]   │
└──────────────────┴────────────────────────────────────────────────────────────────────┘
```

1. **Evidence.** Pick an imported trace, paste a trace id (imported from the source), or drop a file. Shows how
   the trace ended, its review, its steps; warns when a case already points at it.
2. **What it is.** Role: **fix** (it failed and must pass after the fix) or **guard** (it worked and must keep
   working). Title, id (suggested from the title), and what went wrong in the person's words, prefilled from the
   review and masked.
3. **Criteria.** The checks as sentences with blanks ("must call ⟨tool⟩ before ⟨tool⟩", "the answer must
   contain ⟨text⟩", "must end ⟨handed off⟩ with reason ⟨…⟩", "retrieval must return ⟨text⟩", "at most ⟨n⟩ tool
   calls", "no step may fail"), the blanks offered from the trace. Each criterion is evaluated on the original as
   it is written:
   - for a fix, a criterion that **passes** on the original is flagged: it does not describe the failure, so
     passing it later proves nothing;
   - for a guard, one that **fails** on the original is flagged the other way;
   - a guard starts with criteria proposed from what the run did; a fix starts empty, because what correct means
     is a person's statement;
   - **Draft with the AI coder** turns "what went wrong" into proposed criteria, evaluated like the others and
     never approved by the draft.
4. **Cause** (optional). A statement, and anchors picked by clicking steps in a compact step view (a step that
   should have run but did not adds `#absent`). Each anchor is checked as it is added.
5. **Review.** The `case.yaml` that will be written, the results on the original, the level the case starts at
   (Suggested or Cited), and the approval: **Approve the criteria now as jordan** (off by default) or leave them
   proposed for review in the pull request. **Create** writes the file. **Create and replay baseline** also
   replays the unfixed build on a chosen target, so the case can reach Reproduced.

### 3.11 New replay (a wizard)

A dialog with three steps on one screen, Select, Configure, Review and start, with what will run always in view.

- **Select**: cases (by role, by level, only failing ones), traces from the Inbox, or the traces that failed to
  run in an earlier run (a retry).
- **Configure**: the target (`local` or `develop`), the role (candidate, or baseline for the unfixed build),
  labels such as the model, and parallelism. The build the target reports now is shown beside it, with the
  mismatch from Builds when there is one.
- **Review and start**: how many traces, on which target and build, and the exact command to copy
  (`langreplay replay --target local --case … --label model=…`). **Start** begins the run and opens it. The draft
  survives a reload; nothing is sent before Start.

### 3.12 MCP

LangReplay speaks the Model Context Protocol in both directions.

**As an MCP server**, so a coding agent in the developer's editor, or any MCP client, works from the same facts
the UI shows:

**Built** (kernel, stdio): see [../mcp.md](../mcp.md). The UI adds the rest below.

- `langreplay mcp` serves over stdio (built). `langreplay ui` will also serve it at
  `http://127.0.0.1:<port>/mcp` (streamable HTTP, behind the same local token).
- **Read tools**, always on (built): `list_traces`, `get_trace`, `list_cases`, `get_case`, `list_runs`,
  `get_run_report`, `get_comparison`, `get_builds`, `list_failures`, `get_check_reference`. Resources (built):
  `langreplay://case/<id>`, `langreplay://run/<id>/report`, `langreplay://trace/<id>`. Planned with the kernel
  pieces they need: `get_failure_record` (the troubleshooting record), `search_docs` and
  `langreplay://docs/<page>` (docs shipped in the package).
- **Write tools**, off by default and enabled one by one in `mcp.write_tools` (built): `propose_case` (a case
  with proposed criteria, never approved; judge criteria refused), `start_replay` (configured targets only, never
  production), `record_proofs`. Today the MCP client's own confirmation prompt is the approval; with the UI, a
  write call waits for the person to approve it there unless that tool is set to run without asking.
- **Never exposed**: approving criteria, revealing masked values, changing settings. Every result is masked.
- Settings → MCP shows the snippet to paste into a client's configuration and the last calls made.

**As an MCP client**, for what needs the agent's own tools:

- the tool retest (3.7) calls the agent's MCP server with the original arguments: only tools on the read-only
  allow-list, one approval, never production;
- Settings → MCP lists the agent's MCP servers per environment (local, develop), their tools, which tools are on
  the allow-list, and a health check. A token, when one is needed, comes from an environment variable.

The AI coder reads through LangReplay's own read tools. It never gets the agent's tools.

### 3.13 OllaBridge, built in

OllaBridge is an open-source, OpenAI-compatible LLM gateway that runs on the developer's own machine. LangReplay
supports it natively in three places, so its AI features can run on local models and the evidence stays on the
machine.

**1. The model behind LangReplay's own AI**: the AI coder, the `judge` check, Ask the docs.

- **Found, not assumed.** On start, LangReplay asks `http://127.0.0.1:11435/health`. When OllaBridge answers,
  Settings → AI coder offers it with its models. Nothing is turned on without a click.
- **A model picker that tells the truth.** It reads `/v1/models` and lists **Chat models** apart from
  **Presets and workflows**. Presets are not offered for Code mode, because they may not call tools. OllaBridge
  does not report tool support per model, so choosing a model for Code runs one small tool-call test first and
  says what it found.
- **The connection rules are handled.** The base URL always ends in `/v1` (added when missing). Calls from this
  machine need no key. From a container or another host OllaBridge asks for one, so the key comes from
  `OLLABRIDGE_API_KEY`, and a 401 is explained as "OllaBridge accepts calls without a key from this machine
  only".
- **Missing numbers stay missing.** OllaBridge answers without `usage`, so token counts show **not reported**,
  never 0.
- **Upstream limits are visible.** A 429 with `Retry-After` shows in the column as "waiting: rate limited
  upstream", is retried within a budget, and then stops with the reason.

```yaml
models:
  provider: ollabridge                    # base URL defaults to http://127.0.0.1:11435/v1
  model: <a chat model from /v1/models>
  api_key: ${env:OLLABRIDGE_API_KEY:-}    # needed only off this machine
```

**2. A judge without a command.** `{check: judge, model: "ollabridge:<model>", criterion: "…"}` asks that model
directly. It is still a judgement: shown apart, never counted toward Fixed.

**3. When the agent itself uses OllaBridge.**

- **Replay with another model.** A target can say how its model is chosen (`model: {body: model}` or
  `{header: X-Model}`). The New replay wizard then offers OllaBridge's chat models, and the run records
  `model=<name>` as a build label, so Builds and Runs compare models on the same cases.
- **Builds** shows OllaBridge as the target's model gateway (named by `gateway:` on the target): its health, its
  mode, its default model and how many chat models it offers.
- **Troubleshooting** recognises OllaBridge's answers (a 401 for an address it does not trust, a 429 passed on
  from upstream, a model that is not available) and names the layer "the model gateway (OllaBridge)", with what
  it is not.

## 4. Visual language

A developer tool: neutral, dense, calm. Colour carries meaning and nothing else.

| Token | Dark | Light | Used for |
|---|---|---|---|
| `--bg` | `#0B0B0C` | `#FAFAFA` | page |
| `--surface` | `#141414` | `#FFFFFF` | sidebar, cards |
| `--raised` | `#191919` | `#F4F4F5` | rows on hover, inputs |
| `--border` | `#2A2A2A` | `#E4E4E7` | hairlines, 1px only |
| `--text` | `#F0F0F0` | `#18181B` | primary text |
| `--muted` | `#929292` | `#71717A` | secondary text |
| `--accent` | `#6E69F5` | `#5651E8` | focus, the one primary action per screen |
| `--pass` | `#2FA36B` | `#1A7F4E` | a criterion passed, a guard holds |
| `--fail` | `#E5534B` | `#C93C37` | a criterion failed, a regression, a run that broke |
| `--warn` | `#D9902F` | `#B4690E` | needs attention, tool data differed |
| `--said` | `#1B1A2B` | `#F1F0FE` | the tint behind anything a model wrote |

- **Type**: Inter for text, JetBrains Mono for ids, tool names, arguments and counts. 13px body, 12px tables,
  20px page title. No hero text.
- **Shape**: 6px radius, 1px borders, no shadows except on overlays.
- **State is never colour alone**: every chip has a word and, where space allows, an icon.
- **Motion**: 120–160 ms, only when state changes (a row finishing, a drawer opening). Nothing loops except a
  running indicator.
- **Density**: 32px table rows, with a comfortable setting at 40px.
- **Empty, loading and error states** are designed for every screen. The first-run empty Inbox offers the demo.
- **Accessibility**: contrast AA on both themes, visible focus rings, full keyboard reach, `prefers-reduced-motion`
  respected.

## 5. How it is built

- **One process, no Node for users.** `langreplay ui` starts a small HTTP server that serves a prebuilt
  single-page app shipped inside the Python package, plus a JSON API over the same kernel functions the CLI uses.
- **The API returns what the CLI prints.** A run's report is the `langreplay.report/v1` JSON; a comparison is the
  output of `compare`. The UI computes nothing: no counts, no levels, no verdicts in the browser.
- **Local and closed by default.** Binds to `127.0.0.1` only. Every state-changing request needs a token the
  server prints at start (a local page from another site must not be able to trigger a replay). No CORS.
- **Writes are few and visible**: import a trace, start a replay, create a case, approve criteria, record proofs.
  Each shows what it will write before it writes.
- **Live progress** over Server-Sent Events, with polling as the fallback.
- **Front end** (changed when U1 was built): plain ES modules and one stylesheet in
  `src/langreplay/ui/static/`, no framework and no build step. The first plan was React, TypeScript and Vite;
  it would have made every contributor and every release need Node, for screens that only lay out what the server
  computed. DOM is built with a small `h()` helper that only ever sets text, never HTML. If the write-heavy
  screens of U2–U5 (wizards, the AI coder column) outgrow this, a framework can come in then, behind the same
  JSON API.

| API | Kernel function |
|---|---|
| `GET /api/traces` | the store's traces with outcome, signal and case |
| `GET /api/cases`, `GET /api/cases/{id}` | `load_cases`, `load_proofs` |
| `GET /api/runs`, `GET /api/runs/{id}/report` | the store's runs, `verify` |
| `GET /api/compare?trace=&run=&against=` | `compare` |
| `POST /api/import`, `POST /api/replay` | `read_file` / a source's `fetch`, `replay` |
| `POST /api/cases`, `POST /api/cases/{id}/approve` | `propose`, `approve` |
| `GET /api/runs/{id}/events` | replay progress |
| `GET /api/targets`, `POST /api/targets/{name}/check` | each target's running build, checkout and health |
| `POST /api/targets/{name}/build`, `GET /api/jobs/{id}/events` | the target's `build:` command and its output |
| `GET /api/builds`, `GET /api/builds/{id}?compare=` | runs grouped by build fingerprint |
| `GET /api/troubleshooting?tab=runs\|signatures\|traces` | the troubleshooting records |
| `GET /api/runs/{id}/failures/{trace}`, `POST /api/runs/{id}/retry` | one record; a new run of the failed traces |
| `GET /api/docs/{page}`, `GET /api/docs/search?q=` | the docs shipped in the package |
| `GET /api/me`, `GET` / `PUT /api/settings/personal` | identity and personal preferences |
| `GET /api/settings/project`, `POST /api/settings/project/preview`, `PUT /api/settings/project` | `langreplay.yaml`, its change shown before it is written |
| `POST /api/cases/draft/evaluate` | the case wizard: criteria and anchors evaluated on the original before anything is written |
| `POST /api/chat/threads`, `POST /api/chat/threads/{id}/messages` (streamed) | the AI coder |
| `GET /api/chat/proposals/{id}/diff`, `POST /api/chat/proposals/{id}/apply` | a proposed change; copied into the checkout as uncommitted changes |
| `/mcp` | the MCP server over streamable HTTP; the same tools as `langreplay mcp` |

## 6. What the kernel needs first

The UI cannot be better than what the kernel can tell it. Before the first screen:

| Need | Today | Change |
|---|---|---|
| Compare a candidate with any earlier run, not only the original | original vs candidate only | `compare(..., against=<run>)` |
| The two answers word by word | a changed/same flag | a word diff in `compare` |
| Signals on imported traces | scores are stored, not classified | a small rule: bad review, error, unexpected hand-off |
| Progress while a replay runs | a line per finished trace on the terminal | events written to the run folder |
| Runs that replayed the same cases | not grouped | a grouping key on the run manifest |
| Why a run broke | the error text | the troubleshooting record: a rule pack and generic error classes |
| Tool errors grouped across runs | not grouped | a signature: tool + error class |
| Retry the traces that failed | by hand | `replay --retry <run>`, linking the new run to the old one |
| The target's own log in a timeline | not read | an optional `logs:` command on the target |
| What a target runs now | not read | optional `version:` and `health:` on the target |
| Rebuild a target | not possible | an optional `build:` command, run as a job with its output |
| Builds as a list | the build is stored on each run | group runs by build fingerprint |
| Docs in the UI | only in the repository | ship `docs/` inside the package |
| Who approves | `--by` on the command line | default to the personal settings, then `git config user.name` |
| Change `langreplay.yaml` without losing its comments | PyYAML drops comments | a round-trip YAML writer, in the `ui` extra only |
| Criteria evaluated before a case exists | only during `verify` | one function that evaluates criteria and anchors on a trace, for the wizard |
| An MCP server | **built**: `langreplay mcp` (stdio) over `queries.py`, the read side the API will share | serve it over streamable HTTP from `langreplay ui` |
| An MCP client | none | the probe port implemented over MCP, with the read-only allow-list |
| The AI coder | none | a `coder:` adapter: the developer's model with read tools (LangReplay's MCP read tools, the repository at a commit) and edit tools limited to one worktree |
| A separate worktree per proposal | none | `git worktree add` under `.langreplay/worktrees/`, never the checkout; removed when the proposal is discarded |
| OllaBridge as a provider | none | a `models:` provider `ollabridge`: discovery, chat models apart from presets, the `/v1` rule, missing `usage`, 429 back-off |
| Replay with another model | a label typed by hand | `model:` on a target, so a run sets the model and records it |

## 7. Order of work

| Phase | What ships | Done when |
|---|---|---|
| U1 **built** | Read-only: Cases, Case (ladder, three statements, Steps / Answer / Raw, criteria, cause, proofs), Runs, Run, a trace's steps, Builds measured with the targets from `langreplay.yaml`, Documentation with search, the account menu (theme, shortcuts, about). Not in U1: Inbox, Troubleshooting, Settings, "running now" on targets | Everything `verify` and `diff` print is readable in the browser. |
| U2 | Actions: import, the New case and New replay wizards with live progress, approve, record; the Settings dialog; targets now with version and health checks; MCP over HTTP with approval in the UI | A failure goes from Inbox to Fixed without the terminal. |
| U3 | Answer diff, run history, compare two runs and two builds, HTML report export | "Which build was best, measured how" is one screen. |
| U4 | Troubleshooting (records, signatures, retry, target logs), Rebuild, and the tool retest over MCP with its approval step | A cause reaches Isolated from the UI. |
| U5 | The AI coder column: Ask first, then Code with worktrees and Apply; Ask the docs | Every sentence it writes shows a verified anchor, and a proposed change goes to Fixed through Rebuild, Replay and Verify. |

## 8. Decisions

1. **Navigation**: Work (Inbox, Cases, Runs) and System (Builds, Troubleshooting) at the top; Documentation and
   the account at the bottom; Settings as a dialog from the account menu, as in ChatGPT; the AI coder as a chat
   column on the right of every page. Recommended.
2. **Dark and light from the first release.** Recommended: an open-source tool is used on many setups.
3. **The UI ships inside the Python package**, not as a separate app. Recommended: one install, one command.
4. **U1 is read-only.** Recommended: it proves the layout on real data before any write path exists.
5. **Settings writes `langreplay.yaml` only through a shown change, and never holds a secret.** Recommended: the
   file is shared by the team and reviewed in git.
6. **Builds rebuilds only with a configured `build:` command.** Recommended: LangReplay must not guess how an
   agent is built or deployed.
7. **The AI coder writes only to its own worktree and never commits or pushes.** Recommended: the developer
   decides what enters the checkout, and the ladder decides whether it worked.
8. **MCP read tools on by default, write tools off by default.** Recommended: a coding agent can read the facts
   at once; anything that writes or replays is a choice per tool.
9. **Two environments, local and develop.** Recommended for this project; the kernel accepts other names, and
   refuses production whatever it is called.
10. **OllaBridge is the first provider offered when it is found on the machine**, and stays opt-in.
    Recommended: local models keep the evidence on the developer's machine.
