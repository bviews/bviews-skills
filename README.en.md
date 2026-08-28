# bviews-skills

Skills for people who ship with Claude Code or Codex and then have to account for it.

English | [中文](README.md)

| Skill | What it does |
|---|---|
| [dev-hours](skills/dev-hours) | Measures development hours and token cost from your Claude Code and Codex session history, and turns them into a timesheet you can send a client. |

---

## dev-hours

It is the end of the month and the client asks what they are paying for. You have
commits, a vague memory of a hard Tuesday, and no idea whether that feature took
four hours or eleven. Timers don't help: nobody remembers to start them, and half
the work is watching an agent think.

Your transcripts already know. Every message and every tool result carries a
timestamp. Ask for the hours and you get them — per day, per project — together
with a note on what was delivered each day.

![Sample report](docs/screenshots/report.png)

The sample mixes Claude Code and Codex; the report labels the source directly in
the model table and daily detail.

## Install

**Requirements:** Python 3.9+ (already on macOS and Linux). For Excel export,
`pip install openpyxl` once.

### Option 1 — one command (recommended)

```bash
npx skills add bviews/bviews-skills
```

Installs into whichever agent you are using — Claude Code, Cursor, Codex and the
rest. Add `-g` to install it once for every project instead of just this one.

### Option 2 — Claude Code plugin marketplace

Run inside Claude Code:

```
/plugin marketplace add bviews/bviews-skills
/plugin install dev-hours@bviews-skills
```

Or `/plugin` → **Browse and install plugins** → **bviews-skills** → **dev-hours**.
To update later: `/plugin` → **Marketplaces** → **bviews-skills** → **Update marketplace**.

### Option 3 — ask the agent

> Please install the skills from github.com/bviews/bviews-skills

## Use it

`cd` into the project you want to measure and ask in plain language. The directory
you are in is the scope: that directory and everything under it. Ask in `~/work/acme`
and you measure the Acme engagement, nothing else.

> How many hours did I put into this project last week?

> Give me an Excel timesheet for March to send the client, at $85 an hour.

> Make an HTML report of this month and tell me what I delivered each day.

> How much did the API usage cost on this project?

Codex or Claude Code runs the measurement, reads that period's prompts to write
down what was delivered each day, and hands you the file. The delivery notes are
saved, so next month it reuses what it already wrote instead of re-deriving it.

You can also name the skill directly — "use dev-hours for last week" — if it does
not pick it up on its own.

### What you get

| Deliverable | When to ask for it |
|---|---|
| An answer in chat | "how long did X take" — hours per day and project, with the working blocks |
| Excel workbook | Client reconciliation or invoicing, with cost split by agent and model |
| HTML report | A link the client can open, or a monthly summary you keep |

The workbook has three sheets: **Summary** (headline hours and cost, then per
project, per week, per agent and model), **Daily** (one row per day and project with the
working blocks, what was delivered and links to the issues), and **Invoice**
(hours × an editable rate cell, as live formulas, so the client can see how the
total is built).

![Daily sheet of the workbook](docs/screenshots/workbook-daily.png)

A [sample report](examples/report.html) and [workbook](examples/hours.xlsx) built
from made-up data live in [`examples/`](examples), in English and Chinese.

### Four numbers, because "how long" has more than one honest answer

When an agent does the typing, the question splits:

| Number | Means | Use it for |
|---|---|---|
| **Agent hours — sum** | Parallel agents added up. Five agents for an hour = 5 h. | How much work was performed. |
| **Agent hours — dedup** | The same intervals merged. That hour = 1 h. | Machine wall clock. |
| **User hours** | Your own time: reading, deciding, reviewing, typing. | Proof that the human hours are real. |
| **Billable hours** | The union of agent-dedup and user time. Watching the agent counts once. | **The number on the invoice.** |

Reporting only "agent hours" overstates the bill; reporting only your typing time
understates the work. Showing all four is what makes the invoice defensible — and
it gives you an answer when a client asks why a two-hour task cost six.

Details and the exact thresholds: [`references/metrics.md`](skills/dev-hours/references/metrics.md).

## Configure

Nothing personal is baked into the skill. Copy
[`config.example.json`](skills/dev-hours/config.example.json) to
`~/.dev-hours/config.json` (global) or `.dev-hours.json` in a project directory
(one per client):

```json
{
  "lang": "en",
  "timezone": 0,
  "client": "Acme Inc.",
  "currency": "USD",
  "rate": 85,
  "issue_repos": { "default_owner": "acme", "map": { "ops-tools": "acme/ops" } },
  "thresholds": { "agent_gap_max": 600, "user_gap_max": 900 }
}
```

- `lang` — `zh` (the default), `en`, or `auto` to follow the shell locale. Leave it
  out and the skill writes in whatever language you are talking to it in.
- `client`, `currency`, `rate` — what the report and the invoice sheet say.
- `issue_repos` — which repository an issue number in a transcript belongs to, so
  "#412" becomes a feature name instead of a number.
- `thresholds` — tune the counting to how you actually work: long build waits, a
  slower typist, a different idea of when a session counts as parked. Keep them
  stable within an engagement; changing them changes past numbers too.

Or just say what you want for one report — "make it Chinese, ¥600 an hour" — and
the skill passes it through for that run.

## Where the data comes from, and where it goes

- **Reads** `~/.claude/projects/**/*.jsonl` and
  `~/.codex/{sessions,archived_sessions}/**/*.jsonl` — the session history Claude
  Code and Codex already write on your machine. Both are read and merged per
  project; `--source claude|codex` narrows it to one.
- **Writes** `~/.dev-hours/<workspace>/` — a parse cache and your daily notes.
- **Sends** nothing anywhere. The only network call fetches the public
  [LiteLLM price table](https://github.com/BerriAI/litellm) so a newly released
  model gets priced correctly; `DEV_HOURS_NO_PRICING=1` skips even that.

The cache doubles as an archive. Both agents eventually prune old transcripts;
once they do, the cache is the only record left, so entries whose file has
disappeared keep counting instead of silently zeroing out a past month.

The skill also refuses to pad your timesheet with other people's work: delivery
notes may only come from your own transcripts, never from scanning a repository's
commits and PRs. The rules are in
[`references/attribution.md`](skills/dev-hours/references/attribution.md).

## Honest limitations

- Time is inferred from timestamps, not observed. Thinking in the shower, reading
  the spec on paper and arguing in Slack are invisible to it.
- The cost figure is an equivalent API cost. On a subscription it is not what you
  paid; it is useful evidence of the machine work behind the bill.
- Days are split in a fixed timezone (`timezone` in the config). Work past midnight
  lands on the next day.
- A model missing from the price table is flagged rather than costed at zero, so
  the report says "not included" instead of quietly under-reporting.

## Developing

The measurement lives in `skills/dev-hours/scripts/dev_hours.py`; it also runs on
its own if you want hours in a cron job or CI (`--json`, `--xlsx`, `--html`, `--help`).

```bash
python3 -m unittest discover -s tests
```

The suite builds a synthetic transcript tree with known timestamps and checks the
arithmetic — parallel subagents, pruned history, retry deduplication, the
thresholds — then renders both deliverables.

## License

MIT. See [LICENSE](LICENSE).
