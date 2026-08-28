---
name: dev-hours
description: Measure Claude Code and Codex development time from local session history, including agent throughput and wall-clock hours, user hours, billable time, token cost, and client-ready Markdown, HTML, or Excel reports. Use for timesheets, invoices, daily or weekly work reports, or requests such as 统计工时、工时报告、对账。
---

# Development hours

Counts real working time from the session history of the coding agents on this
machine — Claude Code (`~/.claude/projects/`) and Codex (`~/.codex/sessions/`) —
and writes up what was delivered each day. Both are read by default and merged
per project, so a workspace worked on with both agents produces one set of
numbers.

`{skill}` below is the directory this SKILL.md lives in.

## Arguments

`$ARGUMENTS` is optional:

- empty → everything on record
- `2026-08-01` → from that date until today
- `2026-08-01 2026-08-07` → an inclusive range
- `today` / `yesterday` / `week` → resolve with `date` first, in the configured timezone

## Workspace and data

- **The current directory is the scope.** Sessions of this directory *and all its
  subdirectories* are counted, and the workspace name is the directory name. To
  measure a different workspace, `cd` there and run the skill again — do not
  reach for `--root-dir` unless the user cannot cd (it is an escape hatch).
- Local data lives in `~/.dev-hours/<workspace>/`, independent of where you run from:
  - `events-cache.json` — incremental parse cache **and the archive of past
    hours**, for both sources. Agents prune old transcripts; once pruned, this
    file is the only remaining record. Maintained automatically.
  - `summaries.json` — daily delivery notes, `{date: {project: {"s": text, "refs": [[label, url]]}}}`,
    written by this skill (see step 4).
- Both files are **updated incrementally, never rewritten wholesale**. Do not
  delete them and do not clear them to "recalculate from scratch".
- Optional config: `~/.dev-hours/config.json` (or `.dev-hours.json` in the project
  directory). See `{skill}/config.example.json` — language, timezone, currency,
  hourly rate, client name, issue-repo mapping and the counting thresholds. Read
  it before writing summaries; it tells you which repo an issue number belongs to
  and which language to write in.

## Codex sessions

Codex is read the same way and needs no extra flags — but three things about it
are worth knowing before you quote a number from it:

- **Where it comes from.** `~/.codex/sessions/` and `~/.codex/archived_sessions/`
  (`$CODEX_HOME`, or `--codex-root`). Codex names its rollouts by date, not by
  workspace, so a session belongs to a project by the `cwd` it recorded — the
  same "current directory and its subdirectories" scope as everywhere else.
- **Cost is a reference figure, not a bill.** Codex is sold as a subscription;
  the tool prices its tokens at OpenAI's public API list rates, exactly as it
  does for a Claude subscription. Say so when a client asks. A model the price
  table does not know (Codex's internal `codex-auto-review` label, or a
  third-party model routed through Codex) shows as `[NO PRICE!]` and is left out
  of the total rather than counted as free.
- **Reports show the source directly.** HTML and Excel model tables label rows as
  Claude Code or Codex; the console keeps the model id visible (`claude-*` or
  `gpt-*`). Unknown or third-party model ids are labelled Other rather than
  assigned to the wrong agent.

Codex can run multiple tasks or delegated child agents concurrently. Each
matching rollout is a separate timeline: agent "sum" adds the timelines while
"dedup" merges their overlap. Use `--source claude` or `--source codex` to
measure one agent alone; `auto` (the default) reads both and skips whichever is
not installed.

## Language

The scripts default to Chinese (`zh`). Match the deliverable to the person
receiving it:

- The config file pins `lang` → use it as is, pass no `--lang`.
- No `lang` in the config (or no config at all) → pass `--lang` for **the language
  this conversation is in**: `--lang zh` when the user writes Chinese, `--lang en`
  when they write English.
- The user names a language for this report ("给客户出英文的") → that wins over both.

Write the daily summaries in the same language, so the report and the notes
inside it do not disagree.

## Steps

1. Resolve the dates (`today` / `yesterday` / `week` → `YYYY-MM-DD` via `date`).

2. Get the numbers. This step is a deterministic calculation — never estimate the
   figures yourself:

   ```bash
   python3 {skill}/scripts/dev_hours.py --since <from> --until <to> --slots
   ```

   `--slots` lists the working blocks of each day and project (adjacent active
   intervals less than 15 minutes apart are merged into one block).

3. Run it again with `--json` to get the user prompts that say what happened:

   ```bash
   python3 {skill}/scripts/dev_hours.py --since <from> --until <to> --json
   ```

   If the output is large, redirect it to a scratch file and read it in chunks.

4. Before writing daily summaries, **read `~/.dev-hours/<workspace>/summaries.json`**.
   Reuse the entries that already exist; write new ones only for missing days (and
   for today, or days whose numbers clearly changed). **Merge** the new entries back
   — never overwrite the whole file: days outside this range, and days with no
   transcript material this time, must survive untouched.

   A summary is a delivery note for the client: **what was delivered, not how it
   was done.**
   - Write features, fixes and system changes ("brand configuration shipped",
     "fixed the root cause of the failing category filter", "production moved
     behind Caddy").
   - Never use process vocabulary: worktree, subagent, code review, e2e, rebase,
     dispatch. The client is not buying your process.
   - If a prompt only carries an issue/PR number, resolve the title first —
     `gh issue view <n> --repo <owner/repo> --json title` — and write the feature,
     not the number. Use `issue_repos` in the config to map a directory name to a
     repository; if there is no mapping, take it from the directory's git remote.
   - Attach the issues/PRs you mentioned as reference links.
   - **Only the current user's work in these sessions counts.** See
     `references/attribution.md` — this is the easiest thing to get wrong.
   - **Every project with hours that day gets its own summary.** The `--json`
     payload is the checklist: walk `days[<date>]` and write an entry for each
     project in it, under that same project key. A project left out shows up in
     the report as an hours row with a blank line under it.
   - **A summary belongs to the project whose sessions produced it.** Hours are
     attributed by the session's directory, and summaries follow the same rule.
     Work driven from one project's sessions into another repository is written
     under the driving project, with the other repository's issue/PR as a
     reference — never folded into the other project's entry, which would leave
     that project blank and put its hours out of step with its text.
   - One to three bullets per project per day. Ignore greetings and pure
     acknowledgements. `[command] xxx` marks a slash command: a hint about what
     happened that day, never a summary line.
   - Write them in the language decided above.

5. Deliverables, when asked for one:

   ```bash
   # Excel timesheet + invoice sheet, ready to send to a client
   python3 {skill}/scripts/dev_hours.py --since <from> --until <to> --xlsx hours.xlsx --rate 85

   # standalone HTML report (publish as an artifact; keep the same URL on updates)
   python3 {skill}/scripts/dev_hours.py --since <from> --until <to> --html report.html
   ```

   Both pick up `summaries.json` automatically, so run step 4 first. `--rate` and
   `--currency` fill in the invoice sheet; without a rate the sheet still ships,
   with an empty rate cell the client or the user can fill in.

   Excel export needs `openpyxl`; if it is missing the script says so — install it
   with `pip install openpyxl` (or `pip3`), then rerun.

6. Otherwise answer in Markdown:

   ```
   # Development hours <from> ~ <to>

   ## Overview
   (per project: agent sum / agent dedup / user / **billable total** / estimated cost)
   (a total row; if the range spans weeks, a weekly table too)
   (per model: requests / tokens / cost)

   The billable total is the headline number — put it where it cannot be missed.

   ## Daily detail
   ### <date> (<weekday>)  agent Xh / user Xh / total Xh
   - **<project>** (agent Xh / user Xh / total Xh): <what was delivered>
     - agent blocks: 11:06~12:36, 13:07~14:21 … (agent_slots)
     - user blocks: 10:57~11:10, 12:10~12:24 … (user_slots; blocks under 5 min can be dropped)
   ```

## Rules that protect the data

- `references/attribution.md` — never bill a colleague's work as your own, and
  never let pruned history erase hours you already reported. Read it before
  writing summaries or regenerating a report that already went out.
- `references/metrics.md` — what the three time figures mean, and how to explain
  them when a client asks. Read it when the user (or their client) questions a number.

## Quick reference

| Flag | Effect |
|---|---|
| `--slots` | list working blocks per day and project |
| `--json` | machine-readable output including prompts |
| `--xlsx PATH` | Excel workbook: summary, daily timesheet, invoice |
| `--html PATH` | standalone HTML report |
| `--rate N` / `--currency X` | invoice rate and currency |
| `--lang en\|zh` | output language (default `zh`; see **Language** above) |
| `--source claude\|codex\|auto` | which agent history to read (default `auto` = both) |
| `--client NAME` / `--title TEXT` | what the report says at the top |
| `--no-cache` | recompute from what is on disk (loses pruned history — see attribution.md) |
| `--prune-missing` | **destructive**: drop archived sessions from the cache |
