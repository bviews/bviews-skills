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

Token counts come from the `usage` field of assistant events, deduplicated by
`requestId`, split into input, output, cache writes (5 min / 1 h) and cache reads.
Prices are pulled from the public LiteLLM table **on every run**, with a local
cache as fallback, so a newly released model does not need a code change.

If the output shows `[NO PRICE!]`, that model is not in the table yet: say so in
the report ("cost for model X not included") rather than guessing a rate.

On a subscription plan this figure is not a bill — it is the equivalent API cost,
which is what makes it useful evidence of the amount of machine work behind an
invoice.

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
