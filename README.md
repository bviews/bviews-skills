# bviews-skills

Claude Code skills for people who ship with an agent and then have to account for it.

English | [中文](README.zh.md)

| Skill | What it does |
|---|---|
| [dev-hours](skills/dev-hours) | Measures development hours and token cost from your Claude Code session transcripts, and turns them into a timesheet you can send a client. |

---

## dev-hours

**The problem.** It is the end of the month and the client asks what they are
paying for. You have commits, a vague memory of a hard Tuesday, and no idea
whether that feature took four hours or eleven. Timers don't help: nobody
remembers to start them, and half the work is watching an agent think.

Your Claude Code transcripts already know. Every message and every tool result
carries a timestamp. `dev-hours` reads them and produces the numbers — per day,
per project — plus a note on what was delivered each day.

![Sample report](docs/screenshots/report.png)

*(A [sample report](examples/report.html) and [workbook](examples/hours.xlsx)
built from made-up data live in [`examples/`](examples), in English and Chinese.)*

### Four numbers, because "how long" has more than one honest answer

When an agent does the typing, the question splits:

| Number | Means | Use it for |
|---|---|---|
| **Agent hours — sum** | Parallel agents added up. Five agents for an hour = 5 h. | How much work was performed. |
| **Agent hours — dedup** | The same intervals merged. That hour = 1 h. | Machine wall clock. |
| **User hours** | Your own time: reading, deciding, reviewing, typing. | Proof that the human hours are real. |
| **Billable hours** | The union of agent-dedup and user time. Watching the agent counts once. | **The number on the invoice.** |

Reporting only "agent hours" overstates the bill; reporting only your typing time
understates the work. Showing all four is what makes the invoice defensible —
and it gives you an answer when a client asks why a two-hour task cost six.

Details and the exact thresholds: [`skills/dev-hours/references/metrics.md`](skills/dev-hours/references/metrics.md).

### Quick start

Python 3.9+ is all you need; `openpyxl` only for Excel export.

```bash
git clone https://github.com/bviews/bviews-skills.git
cd <the project you want to measure>
python3 ~/bviews-skills/skills/dev-hours/scripts/dev_hours.py --since 2026-03-01 --slots
```

The directory you run it in is the scope: that directory and everything under it.
Run it in `~/work/acme` and you measure the Acme engagement, nothing else.

Output is in Chinese by default — add `--lang en` for English, or set `lang` in the
config once. Asked through the skill, Claude follows whichever language you are
talking to it in unless the config pins one.

```bash
# an Excel timesheet plus an invoice sheet at 85/hour
python3 .../dev_hours.py --since 2026-03-01 --until 2026-03-31 --xlsx march.xlsx --rate 85

# a standalone HTML report
python3 .../dev_hours.py --since 2026-03-01 --html march.html

# machine-readable, including the prompts of each day
python3 .../dev_hours.py --since 2026-03-01 --json > march.json
```

### As a Claude Code skill

The point of the skill is the part a script cannot do: reading the day's prompts
and writing **what was delivered**, in language a client understands, then
folding those notes into the report.

```bash
# option 1: symlink
ln -s "$PWD/bviews-skills/skills/dev-hours" ~/.claude/skills/dev-hours

# option 2: as a plugin marketplace
/plugin marketplace add bviews/bviews-skills
/plugin install dev-hours@bviews-skills
```

Then just ask, in the project you want to measure:

> How many hours did I put into this last week? Make me an Excel timesheet for the client.

Claude runs the script, writes the daily delivery notes into
`~/.dev-hours/<workspace>/summaries.json`, and hands you the workbook. Next month
it reuses the notes it already wrote instead of re-deriving them.

### What you get in the workbook

| Sheet | Contents |
|---|---|
| Summary | Headline hours and cost, then per project, per week, per model. |
| Daily | One row per day and project: hours, cost, the actual working blocks, what was delivered, links to the issues or PRs. |
| Invoice | Hours × an hourly rate in an editable cell, as live formulas — the client can see how the total is built. |

![Daily sheet of the workbook](docs/screenshots/workbook-daily.png)

### Configuration

Everything personal lives in a config file, not in the code. Copy
[`skills/dev-hours/config.example.json`](skills/dev-hours/config.example.json) to
`~/.dev-hours/config.json` (global) or `.dev-hours.json` in a project directory
(per client):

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

`lang` accepts `zh` (the default), `en`, or `auto` to follow the shell locale.
Pinning it here also stops the skill from following the conversation.

`thresholds` is where you tune the counting to how you actually work — long build
waits, a slower typist, a different idea of when a session counts as parked. Keep
them stable within an engagement: changing them changes past numbers too.

Every key also has a flag (`--lang`, `--rate`, `--currency`, `--client`, `--tz`, `--title`).

### Where the data comes from, and where it goes

- **Reads** `~/.claude/projects/**/*.jsonl` — the transcripts Claude Code already
  writes on your machine.
- **Writes** `~/.dev-hours/<workspace>/` — a parse cache and your daily notes.
- **Sends** nothing anywhere. The only network call is fetching the public
  [LiteLLM price table](https://github.com/BerriAI/litellm) so a newly released
  model gets priced correctly; set `DEV_HOURS_NO_PRICING=1` to skip even that.

The cache doubles as an archive. Claude Code eventually prunes old transcripts;
once it does, the cache is the only record left, so entries whose file has
disappeared keep counting instead of silently zeroing out a past month. Only
`--prune-missing` removes them.

### Honest limitations

- Time is inferred from timestamps, not observed. Thinking in the shower, reading
  the spec on paper and arguing in Slack are invisible to it.
- The cost figure is an equivalent API cost. On a subscription it is not what you
  paid; it is useful evidence of the machine work behind the bill.
- Days are split in a fixed timezone (`timezone` in the config). Work past
  midnight lands on the next day.
- A model missing from the price table is flagged `[NO PRICE!]` rather than
  costed at zero — say so in the report instead of guessing.

### Tests

```bash
python3 -m unittest discover -s tests
```

The suite builds a synthetic transcript tree with known timestamps and checks the
arithmetic — parallel subagents, pruned history, retry deduplication, the
thresholds — then renders both deliverables.

## License

MIT. See [LICENSE](LICENSE).
