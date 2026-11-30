# bviews-skills

Skills for people who ship with Claude Code or Codex and then have to account for it.

English | [中文](README.md)

| Skill | What it does |
|---|---|
| [dev-hours](skills/dev-hours) | Measures development hours and token cost from your Claude Code, Codex, Pi (including Cindy), and Antigravity CLI session history, and turns them into a timesheet you can send a client. |
| [log-hours](skills/log-hours) | Logs the work no agent saw — design sessions, meetings, research — in one sentence, so the next dev-hours run counts it. Ships together with dev-hours. |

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
No date range means incremental: it picks up from the last day it wrote a note
and runs to today (the first run is the full history; say "full" to force one).

You can also name the skill directly — "use dev-hours for last week" — if it does
not pick it up on its own.

### What you get

| Deliverable | When to ask for it |
|---|---|
| An answer in chat | "how long did X take" — hours per day and project, with the working blocks |
| Excel workbook | Client reconciliation or invoicing, with cost split by agent and model |
| HTML report | A link the client can open, or a monthly summary you keep |

The workbook has three sheets: **Summary** (headline hours and cost, then per
project, per week, per agent and model), **Daily** (one row per day: the projects it touched,
the blocks of the day that were occupied, what each of them delivered, and links
to the issues), and **Invoice**
(hours × an editable rate cell, as live formulas, so the client can see how the
total is built).

It shows only what the client is buying: billable hours, cost, and one column of
working blocks with the agent's and yours merged into it. How the hours split
between agent and human, and where the tokens went, is internal — ask for it
("include the agent hours too") and it comes back (`--xlsx-detail`).

![Daily sheet of the workbook](docs/screenshots/workbook-daily.png)

A [sample report](examples/report.html) and [workbook](examples/hours.xlsx) built
from made-up data live in [`examples/`](examples), in English and Chinese.

### Projects are repositories, not the directory you launched from

My `~/projects/RiverTeam` holds several repositories. The session was started at
the RiverTeam root because that run had to touch `qagent-saas` and `qagent-aas`
both. Filing all of it under "RiverTeam root" is useless on an invoice.

So the project is read out of the transcript: every event carries the directory it
happened in, and the files the agent edited and the commands it ran name their
own. A directory carrying a `.git` is a repository, and that stretch's hours,
tokens and prompts are filed under it.

Where the session was started does not matter: one opened in `api` that spends
the afternoon in `web` spent it on `web`. Worktrees are the repository they
belong to (`api.worktrees/x`, `api-wt-x`, `api/.claude/worktrees/x` are all
`api`), pruned ones included — those are recognised by name.

What keeps it from inventing anything is what counts as evidence, in order:

1. **what the event named** — the file an edit wrote, the directory a command
   `cd`-ed into: a deliberate act;
2. **the shell's own directory**, recorded on every event, as the fallback.

A file merely read next door leaves no trace, and neither does `git -C`: looking
is not working. So it under-attributes rather than over — a repository driven
entirely through one-shot `cd other && …` commands from somewhere else earns
only the moments those commands name. Work pointing at no repository stays under
`<workspace> root`.

The reverse holds too: a session opened here that spends an hour in a repository
*outside* the workspace — your own tooling, another client, a library you
maintain — is not doing this workspace's work, so that hour is dropped rather
than banked under the root. The console says how much it removed:

```
Excluded: 7.3h (44 message(s)) spent in repositories outside this workspace …
```

Only a repository counts as "somewhere else"; a scratch file, `/tmp` or the
agent's own state directory says nothing about whose hour it is.
`--keep-outside-work` counts it anyway.

`--no-subprojects` turns the whole detection off.

### Four numbers, because "how long" has more than one honest answer

When an agent does the typing, the question splits:

| Number | Means | Use it for |
|---|---|---|
| **Agent hours — sum** | Parallel agents added up. Five agents for an hour = 5 h. | How much work was performed. |
| **Agent hours — dedup** | The same intervals merged. That hour = 1 h. | Machine wall clock. |
| **User hours** | Your own time: reading, deciding, reviewing, typing — plus the design and meetings you logged by hand. | Proof that the human hours are real. |
| **Billable hours** | The union of agent-dedup and user time. Watching the agent counts once. | **The number on the invoice.** |

Reporting only "agent hours" overstates the bill; reporting only your typing time
understates the work. Showing all four is what makes the invoice defensible — and
it gives you an answer when a client asks why a two-hour task cost six.

Details and the exact thresholds: [`references/metrics.md`](skills/dev-hours/references/metrics.md).

### Work no agent saw still counts

Two hours of design in Claude Design, an hour on a call with the client, an
afternoon with the spec: no transcript, so the tool cannot see it. The companion
**log-hours** skill is for exactly that — one sentence, one entry:

> Log it: 2 to 4 this afternoon in Claude Design on the qagent-desktop settings page

> Yesterday morning, an hour with the client on requirements, file it under qagent-saas

It goes into `~/.dev-hours/<workspace>/manual.jsonl` (one JSON object per line,
readable and editable), and the next dev-hours run counts it **as user hours** —
it is you working either way, so it gets no column and no second sheet, only its
one-line note in the day's detail. An entry with a start and an end deduplicates
like everything else: the hour in a meeting while a subagent kept running is one
hour on the bill. An entry that only says "two hours" is added on top, and the
report says how much was counted that way. The project must be a repository the
workspace already has, so the invoice does not grow a row nobody asked for.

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

- **Reads** `~/.claude/projects/**/*.jsonl`,
  `~/.codex/{sessions,archived_sessions}/**/*.jsonl`,
  `~/.pi/agent/sessions/**/*.jsonl` (plus Cindy homes), and
  `~/.gemini/antigravity-cli/brain/<cid>/.system_generated/logs/transcript_full.jsonl`
  (falling back to `transcript.jsonl`, with read-only metadata from
  `conversation_summaries.db` and `history.jsonl`) — the session history these
  agents already write on your machine. All are discovered and merged per
  repository by default; `--source claude|codex|pi|antigravity` narrows it to
  one, and Antigravity roots also accept `ANTIGRAVITY_HOME`,
  `ANTIGRAVITY_EXECUTABLE_DATA_DIR`, or repeatable `--antigravity-root` flags.
  Only JSONL transcripts (Antigravity CLI) are supported; encrypted binary `.pb`
  conversations from Antigravity IDE/Desktop are not supported.
- **Reads** `~/.dev-hours/<workspace>/manual.jsonl` — the work you logged by
  hand with log-hours because no agent saw it; `--no-manual` leaves it out.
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
  the spec on paper and arguing in Slack are invisible to it — unless you log
  them with log-hours. Even then it records what you said, and never mines your
  calendar or chat history to fill in the rest.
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
