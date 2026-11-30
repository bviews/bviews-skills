# What the numbers mean

When an agent does the typing, "how long did that take" has more than one honest
answer. This tool reports all of them rather than picking one quietly.

## Agent hours

Measured per session: the gap between consecutive events counts when the later
event comes from the agent (an assistant reply, a tool result). A gap longer than
`agent_gap_max` (default 10 min) means the session was parked and is dropped.

The data includes the main session and the transcripts of background subagents
(`<sessionId>/subagents/**/agent-*.jsonl`). Foreground subagents write into the
same file as their parent and are merged by timestamp, so nothing is counted twice.

Codex, Pi, and Antigravity CLI child agents have separate transcripts too. Each
rollout/session is one timeline, and inherited parent prompts or `SYSTEM_MESSAGE`
dispatches never count as human input. Automatic title and approval-check
sessions are excluded unless `--include-background` is set. Where multiple
runtimes worked on the same project at the same time, the timelines overlap
— the sum adds them up, the dedup counts that wall clock once.

Two flavours, both reported:

- **Sum** — parallel agents add up. Five agents working an hour is 5 hours. This
  measures how much work was performed.
- **Dedup** — parallel intervals are merged. That same hour is 1 hour. This
  measures wall clock.

The total row merges across projects too, so it is smaller than the sum of the
project rows.

## User hours

Measured on a **global timeline** rather than per session, because there is one
human and their attention is not split by session boundaries. Each hand-typed
message costs the gap since the previous message *anywhere* — reading output,
watching the agent, thinking, typing — and is charged to the project that message
belongs to.

- A gap longer than `user_gap_max` (default 15 min) means the human left; only
  `max(user_away_credit, typing estimate)` is credited.
- Every message credits at least a typing estimate (`typing_speed`, default
  0.75 s/char, clamped to 30 s … 8 min), so the first message of a session is
  never free.
- Identical messages in the same project within 5 minutes are retries and are
  counted once.

The timeline is global across sources too: a message typed into Codex five
minutes after one typed into Claude Code costs those five minutes once.

**What counts as a hand-typed message in Claude Code.** A slash command is one:
`/issue-dev ship the reset-password flow` is a person deciding and typing, and it
is frequently the only message in a session that then runs for hours. It is
credited like any other message, with the arguments counting towards the typing
estimate, and appears in the prompts as `[command] /issue-dev ...`. Output echoed
back into the transcript (`<local-command-stdout>`) is not typing.

A Claude Code Project hands work to a local session as a `<wake>`: the message
that woke it, wrapped in the project and thread it was sent in. Only the text of
the `from="human"` messages inside counts towards the typing estimate, not the
envelope. The coordinator's `<relay>` that spawns the session is a Claude writing
to a Claude, and is not typing at all; neither is any prompt the harness marks as
its own (`isMeta`, or `promptSource: system`), such as a `/loop` tick or a
scheduled task resuming.

**What counts as a hand-typed message in Codex.** Depending on the CLI version a
message shows up as a `user_message` event, or only as the `response_item` that
went to the model — the same channel the app uses to inject `<app-context>`,
`<recommended_plugins>`, `<environment_context>`, `<user_instructions>`,
AGENTS.md contents, automation `<heartbeat>`s and `role: developer` preambles.
Those injected blocks are dropped: they are the app talking, not the human. When
both channels record the same message it is credited once.

Cindy's UI-language note is stripped from the beginning of a message while the
actual request is kept. Pi user messages follow the same rule. Antigravity CLI
`USER_INPUT` messages extract `<USER_REQUEST>` content while dropping system
metadata wrappers (`<ADDITIONAL_METADATA>`, `<USER_SETTINGS_CHANGE>`);
`SYSTEM_MESSAGE` events and delegated child conversations never earn user time.
Delegated child messages are instructions from the parent agent, so they do not
earn user time.

### Work logged by hand is user hours too

Work that touched no coding agent leaves no transcript: a design session in a
web tool, a meeting, a call with the client, an afternoon with a spec. It is
written down by hand instead — the `log-hours` skill, or `scripts/log_hours.py`
directly — into `~/.dev-hours/<workspace>/manual.jsonl`, one JSON object per
line, and read back by every run (`--no-manual` leaves it out).

It is counted **as user hours**, not as a figure of its own: the same person
doing the same kind of work, and a report that split it out would be asking the
client to care how the time was recorded. Only the notes are kept apart, because
nothing else says what that time was.

An entry is one stretch of work: a date, a project, a kind (design, meeting,
research, review, ops, support, writing, other), a one-line note, optional
reference links, and **either** a start and an end **or** a duration in minutes.
The difference decides how it is counted:

- **With a start and an end** it is an interval like any agent or user interval
  and merges with them. A meeting held while a subagent kept running is one
  hour, not two; so is an hour of meeting during which a few messages were also
  typed at an agent — user hours are the union of those intervals, not their
  sum. This is the form to prefer.
- **With a duration only** it has no position on the clock, so it cannot be
  merged with anything: it is added on top and the report says how much of the
  total was counted that way (`user_hours_unanchored`). Use it when the time of
  day is genuinely unknown, not to save typing.

The project must be one the workspace already files hours under (a repository
in it, or the workspace root): a name of its own would become a row of its own
on the invoice. `log_hours.py projects` lists the names; `--force` overrides.

There is no column, card or legend entry for it anywhere: the hours are inside
`user_hours`, the blocks inside `user_slots`, and a workspace that never logs
reads exactly as before. Logged work carries no tokens and no cost.

JSON fields: `user_hours_unanchored` at the top level (how much was logged
without a time of day), and `manual_entries` per day and project — the entries
themselves, note and all. The notes are the only record of that work: fold them
into the day's delivery summary.

## Billable hours (the headline)

The union of the deduplicated agent intervals and the user intervals (logged
work among them): the wall clock this work actually occupied. Watching the agent
work is counted once, so

    max(agent dedup, user) ≤ billable ≤ agent dedup + user

(plus any duration-only logged entries, which cannot join the union and are
added on top).

Again merged across projects on the total row. **This is the number to invoice.**
The agent "sum" measures throughput, not time on the clock — quoting it as hours
worked would overstate the bill.

JSON fields: `total_hours` per day and project, `day_total_hours` per day across
projects, `total_hours` at the top level for the whole range.

## Cost

For Claude Code, token counts come from the `usage` field of assistant events,
deduplicated by `requestId`, split into input, output, cache writes (5 min / 1 h)
and cache reads.

For Codex they come from the per-turn `token_count` events. That format reports
the turn's own usage next to a running session total; the per-turn value is used,
and only when the running total actually moved, so a re-emitted snapshot is not
counted twice. Rollouts carry no request id, so the rollout filename plus the turn
number stands in for one. Three differences follow from how Codex counts:

- `input_tokens` **includes** the cached part, so the split is
  `input = input − cached`, `cache read = cached`.
- `output_tokens` already includes reasoning tokens; there is no separate
  reasoning line.
- Codex never writes cache, so its **cache write column is always 0**. A Codex-only
  workspace showing 0 cache writes is correct, not a bug.

Prices are pulled from the public LiteLLM table **on every run**, with a local
cache and a small built-in gpt-5 table as fallback, so a newly released model
does not need a code change.

If the output shows `[NO PRICE!]`, that model is not in the table: say so in the
report ("cost for model X not included") rather than guessing a rate. The usual
suspects are Codex's internal `codex-auto-review` label — a review pass, not a
purchasable model — and third-party models routed through Codex.

On a subscription plan this figure is not a bill — it is the equivalent API cost,
which is what makes it useful evidence of the amount of machine work behind an
invoice. **Codex is only sold as a subscription**, so its column is always that
kind of estimate; never present it as an amount OpenAI charged.

Pi's `input`, `output`, `cacheRead` and `cacheWrite` usage fields are read
directly; reasoning is already included in output. Its cache writes have no
TTL breakdown and use the unsplit cache-write column. Unknown model prices
remain explicitly unpriced.

For Antigravity CLI, token usage comes from `PLANNER_RESPONSE` events
(`input_tokens`, `output_tokens`, `cache_read_tokens`), deduplicated by
conversation and `step_index`. Like Claude Code, `input_tokens` already excludes
`cache_read_tokens`. Internal or preview model ids absent from the LiteLLM table
stay flagged as `[NO PRICE!]` rather than being guessed.

The per-model table labels the recorded runtime (Claude Code, Codex, Pi or
Antigravity). The same model can be used through several runtimes; their labels
are combined. Older payloads without runtime metadata fall back to model-name
inference.

## Which project an hour belongs to

A session directory is not a project. Work is filed under the repository the
session was actually in at that moment: every event carries the directory it
happened in, and the edits and shell commands it ran name their own, so one
session opened in a workspace of several repositories contributes to each of
them — hours, tokens and prompts alike. A directory counts as a repository when
it carries a `.git` (`projects.markers` in the config).

Where the session was started does not enter into it: one opened in `api` that
spends the afternoon in `web` spent it on `web`, and a Codex rollout retargeted
mid-session follows the same way. Worktrees are the repository they belong to,
including the ones already pruned, which are recognised by name
(`api.worktrees/x`, `api-wt-x`, `api/.claude/worktrees/x` are all `api`).

What keeps this from inventing anything is what counts as evidence, in order:

1. **what the event named** — the file an edit wrote, the directory a command
   `cd`-ed into. A deliberate act.
2. **the shell's own directory**, recorded on every event, as the fallback.

A file merely read somewhere else leaves no trace, and neither does `git -C`:
looking is not working. The bias is therefore towards under-attribution. A
repository worked on entirely through one-shot `cd other && …` commands run from
another repository's worktree — where the shell never moves — earns only the
moments those commands name, and reads lower than the effort felt. Work pointing
at no repository at all stays under the workspace root, reported as
`<workspace> root`.

`--no-subprojects` switches the whole thing off. The totals do not change either
way — only how they are split.

### Work that belongs to another workspace

The same reading answers the opposite question. A session opened here can spend
an hour in a repository somewhere else — your own tooling, another client, a
library you maintain — and that hour is not this workspace's. It is dropped
rather than banked under the workspace root, and the console reports the total
it removed so the number is never silently smaller:

    Excluded: 7.3h (44 message(s)) spent in repositories outside this workspace …

`outside_hours` and `outside_messages` carry the same figures in the `--json`
payload. Only a repository counts as "somewhere else"; a scratch file, `/tmp` or
the agent's own state directory is where work *about* this workspace spills, so
it never moves an hour anywhere. The message that drove the excluded work stays
on the user timeline even though nothing is credited for it, so the next
message is still measured from it rather than being treated as a fresh start.

`--keep-outside-work` counts it, which is what every version before this did.

## Explaining this to a client

- *"Why is 'agent hours' larger than the total?"* Because several agents ran at
  once. The larger number is work performed; the total is time on the clock. Only
  the total is billed.
- *"Why are there user hours at all if the agent wrote the code?"* Reading output,
  deciding what to do next, reviewing and correcting are the work. The tool
  measures them from the message timeline instead of guessing.
- *"Why does this block show almost no user hours?"* Because one line started it.
  A slash command fired off in a sentence and left to run buys an hour of agent
  time for a few seconds of typing; the user column is credited that typing and
  no more. It is real, not a rounding artefact — values under 0.05h print with
  two decimals so they never read as zero.
- *"Can I see when this happened?"* Yes — the daily sheet lists the working blocks
  for every day and project: the agent's and yours merged, so each block is a
  stretch of the day this work occupied.
- *"Where do the meeting hours come from? There is no transcript of a meeting."*
  From the log: they were written down by hand, with a time of day, and counted
  as user hours like everything else the person did. The note next to them says
  what the meeting was.
- *"Why is my work split into these repositories? I only opened one session."*
  Because the session worked in several. The repository is read off the directory
  each event happened in, not off where the session was launched, so a workspace
  holding `api` and `web` bills as `api` and `web`.

## Tuning

Every threshold lives in the config (`thresholds`), so a workflow with long build
waits or a slower typist can adjust without touching the code. Keep the settings
stable across an engagement — changing them mid-project changes past numbers too.
