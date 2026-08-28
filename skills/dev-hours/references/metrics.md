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

Codex has no subagent concept: one rollout is one timeline, and every record in
it carries a timestamp, so the same gap rule applies unchanged. Where Claude Code
and Codex worked on the same project at the same time, the two timelines overlap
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

**What counts as a hand-typed message in Codex.** Depending on the CLI version a
message shows up as a `user_message` event, or only as the `response_item` that
went to the model — the same channel the app uses to inject `<app-context>`,
`<recommended_plugins>`, `<environment_context>`, `<user_instructions>`,
AGENTS.md contents, automation `<heartbeat>`s and `role: developer` preambles.
Those injected blocks are dropped: they are the app talking, not the human. When
both channels record the same message it is credited once.

## Billable hours (the headline)

The union of the deduplicated agent intervals and the user intervals: the wall
clock this work actually occupied. Watching the agent work is counted once, so

    max(agent dedup, user) ≤ billable ≤ agent dedup + user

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
counted twice. Rollouts carry no request id, so the file path plus the turn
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

The per-model table doubles as the per-source table: `claude-*` is Claude Code,
`gpt-*` is Codex.

## Explaining this to a client

- *"Why is 'agent hours' larger than the total?"* Because several agents ran at
  once. The larger number is work performed; the total is time on the clock. Only
  the total is billed.
- *"Why are there user hours at all if the agent wrote the code?"* Reading output,
  deciding what to do next, reviewing and correcting are the work. The tool
  measures them from the message timeline instead of guessing.
- *"Can I see when this happened?"* Yes — the daily sheet lists the working blocks
  for every day and project.

## Tuning

Every threshold lives in the config (`thresholds`), so a workflow with long build
waits or a slower typist can adjust without touching the code. Keep the settings
stable across an engagement — changing them mid-project changes past numbers too.
