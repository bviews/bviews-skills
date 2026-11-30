---
name: dev-hours
description: Measure local Claude Code, Codex, Pi, and Antigravity CLI development time, automatically including Cindy sessions, with agent and user hours, token cost, and Markdown, HTML, or Excel reports. Use for timesheets, invoices, work reports, or requests such as 统计工时、工时报告、对账。
---

# Development hours

Counts real working time from the session history of the coding agents on this
machine — Claude Code, Codex, Pi (including their sessions inside Cindy), and
Antigravity CLI — plus the work logged by hand that no agent saw (`log-hours`),
and writes up what was delivered each day. All of it is read by default and
merged per project, so a workspace worked on with several agents and a few
meetings produces one set of numbers.

## Automatic history discovery

No extra flags are needed for Cindy or Antigravity CLI. The script combines
these existing local histories, regardless of which harness runs the skill:

- Claude Code: `~/.claude/projects/` and `$CLAUDE_CONFIG_DIR/projects/`.
- Codex: `~/.codex/` and `$CODEX_HOME`, including `archived_sessions/`.
- Pi: `~/.pi/agent/` and `$PI_CODING_AGENT_DIR`.
- Antigravity CLI: `~/.gemini/antigravity-cli/`, `$ANTIGRAVITY_HOME`, and
  `$ANTIGRAVITY_EXECUTABLE_DATA_DIR`, reading
  `brain/<cid>/.system_generated/logs/transcript_full.jsonl` (falling back to
  `transcript.jsonl`; overlapping `chunks/` slices are never scanned) with
  read-only workspace/subagent metadata from `conversation_summaries.db` and
  `history.jsonl`. Only JSONL transcripts (Antigravity CLI) are supported;
  Antigravity IDE/Desktop encrypted binary `.pb` conversations under
  `~/.gemini/antigravity/conversations/` are not supported.
- Cindy: `codex-home/`, legacy `claude-home/projects/`, and
  `pi-agent-home/` under Cindy's application-data directories. Current Cindy
  Claude Code sessions use the normal Claude config directory. Pi's durable
  child sessions are included too.

Cindy directories are found under macOS `~/Library/Application Support/`,
Windows `%APPDATA%`, or Linux `$XDG_CONFIG_HOME` (default `~/.config`), with
`$XDT_USER_DATA_DIR` and local `~/.xdt-server/v1/` also checked. Discovery reads
transcript files, not the app database; it does not start Cindy or connect to
remote machines. A remaining history is usable even if its app was uninstalled.

The console lists the roots scanned, workspace-matching session counts (before
date filtering), and excluded
background sessions; `--json` includes the same inventory in `sources`.
Model entries carry their actual runtime in `sources`, so a GPT model used
through Pi is labelled Pi in HTML/Excel rather than Codex.

Automatic title generation and approval-check sessions are excluded by default.
`--include-background` includes their agent work and tokens, never human typing.
Ordinary delegated agents remain included, but inherited prompts and parent
instructions earn no user time. Cindy's UI-language note is removed while
preserving the user's request and its contribution to the summary.

`--root`, `--codex-root`, `--pi-root`, and `--antigravity-root` each replace
discovery for that format and can be repeated to combine explicit roots.
`--cindy-root` overrides Cindy's directory discovery for custom installations.
`--no-cindy` disables automatic Cindy discovery; explicitly configured agent
environment homes still apply.
Copies of a session across discovered homes or archives count once, using the
most complete file. Existing cached history is preserved, including pruned files.

`{skill}` below is the directory this SKILL.md lives in.

## Arguments

`$ARGUMENTS` is optional:

- empty → **incremental**: `--since last`, i.e. from the last day that already
  has a delivery summary (inclusive, because that day may have gained sessions
  since it was written) up to today. The script prints which day it picked. A
  workspace with no `summaries.json` yet is a first run and is measured in full.
- `全量` / `从头` / `全部` / `all` / `full` → everything on record (no `--since`)
- `2026-08-01` → from that date until today
- `2026-08-01 2026-08-07` → an inclusive range
- `today` / `yesterday` / `week` → resolve with `date` first, in the configured timezone

The incremental run is the routine one: it writes summaries for the new days
and answers for that range. When the user also wants the whole-period picture
("累计多少了"), add the headline totals from a second, full run rather than
turning the incremental run into a full one.

## Workspace and data

- **The current directory is the scope.** Sessions of this directory *and all its
  subdirectories* are counted, and the workspace name is the directory name. To
  measure a different workspace, `cd` there and run the skill again — do not
  reach for `--root-dir` unless the user cannot cd (it is an escape hatch).
  A session launched elsewhere is also found when its recorded working
  directories, edits or commands explicitly point into this workspace. Merely
  reading a file here does not import the other session. When the user asks for
  all work across projects, select their common parent as the scope; the default
  does not automatically become the entire computer.
- Local data lives in `~/.dev-hours/<workspace>/`, independent of where you run from:
  - `events-cache.json` — incremental parse cache **and the archive of past
    hours**, for all supported sources. Agents prune old transcripts; once pruned, this
    file is the only remaining record. Maintained automatically.
  - `summaries.json` — daily delivery notes, `{date: {project: {"s": text, "refs": [[label, url]]}}}`,
    written by this skill (see step 4).
  - `manual.jsonl` — work that touched no agent (design sessions, meetings,
    calls), one JSON object per line, written by the `log-hours` skill. Read on
    every run; `--no-manual` leaves it out. See **Work that never touched an agent**.
- These files are **updated incrementally, never rewritten wholesale**. Do not
  delete them and do not clear them to "recalculate from scratch".
- Optional config: `~/.dev-hours/config.json` (or `.dev-hours.json` in the project
  directory). See `{skill}/config.example.json` — language, timezone, currency,
  hourly rate, client name, issue-repo mapping and the counting thresholds. Read
  it before writing summaries; it tells you which repo an issue number belongs to
  and which language to write in.

## Projects inside the workspace

**A session directory is not a project.** A workspace like `~/work/RiverTeam` is
often just a folder holding several repositories: the agent was started there so
it could work across `RiverTeam/api` and `RiverTeam/web` in one go. Filing those
hours under "RiverTeam root" is where the session lived, and useless on an
invoice.

So the repository each stretch of a session actually worked in is read out of the
transcript, and the hours, the tokens and the prompts are filed under it —
**wherever the session was started**. A session opened in `api` that spends the
afternoon in `web` spent it on `web`. A directory counts as a repository when it
carries a `.git` (configurable: `projects.markers`); its worktrees
(`api.worktrees/x`, `api/.claude/worktrees/x`, `api-wt-x`) are the repository,
not projects of their own, and a worktree already pruned is still recognised by
its name.

What keeps this honest is not a rule about names but **what counts as
evidence**, in this order:

1. what the event itself named — a file an edit wrote, a directory a command
   `cd`-ed into;
2. the shell's own directory, recorded on every event.

A file merely *read* elsewhere leaves no trace, and neither does `git -C`: both
are looking, not working. So the usual failure mode is under-attribution, not
over: a repository worked on entirely through one-shot `cd other && …` commands
issued from another repository's worktree only earns the moments those commands
name. Say so if a number looks low.

**Nothing is invented.** Work that points at no repository — the workspace root
itself, or a workspace that is one plain repository — stays under the workspace
root, which shows up as "<workspace> root". Seeing that row is normal.

### Work that is not this workspace's

A session opened here can spend an hour in a repository somewhere else — the
person's own tooling, another client, a library they maintain. That hour is not
this workspace's to bill, and it is **dropped**, not banked under the workspace
root. The console says how much:

```
Excluded: 7.3h (44 message(s)) spent in repositories outside this workspace …
```

Say that number out loud when the user asks why a total moved. Only a repository
counts as "somewhere else": a scratch file, a temp directory or the agent's own
state directory says nothing about whose work an hour is, so those never move
anything. `--keep-outside-work` counts it anyway.

`--no-subprojects` turns the whole detection off and files everything under the
session directory, if you ever need to compare against the old numbers.

## Codex sessions

Codex is read the same way and needs no extra flags — but three things about it
are worth knowing before you quote a number from it:

- **Where it comes from.** `~/.codex/sessions/` and `~/.codex/archived_sessions/`
  plus Cindy's Codex home (see automatic discovery above). Codex names its rollouts by date, not by
  workspace, so a session belongs to a project by the `cwd` it recorded — the
  same "current directory and its subdirectories" scope as everywhere else.
- **Cost is a reference figure, not a bill.** Codex is sold as a subscription;
  the tool prices its tokens at OpenAI's public API list rates, exactly as it
  does for a Claude subscription. Say so when a client asks. A model the price
  table does not know (Codex's internal `codex-auto-review` label, or a
  third-party model routed through Codex) shows as `[NO PRICE!]` and is left out
  of the total rather than counted as free.
- **Reports show the source directly.** HTML and Excel model tables use the
  recorded runtime (Claude Code, Codex, Pi or Antigravity); the console keeps
  the model id visible. Older payloads without runtime metadata use model-name
  inference.

Codex can run multiple tasks or delegated child agents concurrently. Each
matching rollout is a separate timeline: agent "sum" adds the timelines while
"dedup" merges their overlap. Use `--source claude` or `--source codex` to
measure one agent alone; `auto` (the default) reads all supported formats and skips whichever is
not installed.

## Work that never touched an agent

A design session in Claude Design, a meeting, a call with the client, an
afternoon reading a spec: real work, no transcript. It is logged by hand into
`~/.dev-hours/<workspace>/manual.jsonl` — by the **`log-hours` skill** when the
user says "记一下…" / "log …", or directly:

```bash
python3 {skill}/scripts/log_hours.py add --date 2026-09-17 --start 14:00 --end 16:00 \
    --project qagent-desktop --kind design --note "设置页设计（Claude Design）"
python3 {skill}/scripts/log_hours.py list --since 2026-09-01
python3 {skill}/scripts/log_hours.py projects     # names an entry may be filed under
```

This skill only *reads* that file; it never writes it. What matters here:

- **Logged work is user hours, not a category of its own.** It is the same
  person doing the same kind of work, so it is counted in `user_hours` and
  nowhere else — no column, card or legend. An entry with a start and an end is
  an interval like the agent's and the user's and merges with them, so a meeting
  held while a subagent kept running is one hour. An entry with only a duration
  is added on top and the console says how much was counted that way — mention
  it if the user asks why a total looks high.
- **The `--json` payload carries the entries** (`manual_entries` per day and
  project: kind, note, slot, hours, refs). Those notes are the only record of
  that work, so step 4 must fold them into the day's summary; a project whose
  hours are all logged still gets a summary, and its notes are the material.
- A malformed line stops the run and names the line; fix the file, do not
  delete it.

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

1. Resolve the dates (`today` / `yesterday` / `week` → `YYYY-MM-DD` via `date`;
   no arguments → `--since last`, no `--until`).

2. Get the numbers. This step is a deterministic calculation — never estimate the
   figures yourself:

   ```bash
   python3 {skill}/scripts/dev_hours.py --since <from> --until <to> --slots
   # the incremental default:
   python3 {skill}/scripts/dev_hours.py --since last --slots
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
   for today, or days whose numbers clearly changed). On an incremental run the
   first day of the range already has a summary: re-read that day's prompts and
   extend the summary only if the day gained work since it was written. **Merge**
   the new entries back — never overwrite the whole file: days outside this
   range, and days with no transcript material this time, must survive untouched.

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
   - **Logged work goes into the same summary.** `manual_entries` in the payload
     are the design sessions, meetings and calls the user logged by hand for
     that day and project; write what they delivered ("settings page designed",
     "requirements confirmed with the client") alongside the agent work, and
     carry their `refs` over. Do not leave them out because they have no
     transcript — the note is the transcript.
   - **A summary belongs to the project whose sessions produced it.** Hours are
     attributed by the repository the session worked in, and summaries follow the
     same rule.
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

   A published HTML report is a whole-period document: when one already exists
   for this workspace (an artifact URL the user or memory points at), regenerate
   it **without** `--since`/`--until` and republish to the same URL, so the link
   never goes stale while the summaries move on. An incremental run that only
   writes summaries does not touch it unless the user asks for the report.

   **The workbook is deliberately narrow**: billable hours, cost, and one column
   of working blocks with the agent's and the user's merged into it. The split
   between agent and user hours, and the token counts behind the cost, are an
   internal matter — add them with `--xlsx-detail` only when the user asks for
   them ("把 Agent 工时也导出来", "show the token breakdown").

   **The Daily sheet is one line per day**, not per project: the projects of a
   day are listed in one cell (`api、web`), their blocks merge into one span,
   and each project's delivery note is named on its own line. The hours on that
   line are the *day's* — billable and agent-dedup merge across projects, so
   the column adds up to the headline instead of overshooting it. That makes
   step 4 matter more, not less: a project with hours and no summary now leaves
   an unnamed project in a shared cell.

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
     - working blocks: 10:57~12:36, 13:07~14:21 … (work_slots; blocks under 5 min
       can be dropped. `agent_slots` / `user_slots` are still there when someone
       asks to see them apart)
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
| `--since last` | incremental: from the last day with a summary (inclusive); full run when there is none |
| `--slots` | list working blocks per day and project |
| `--json` | machine-readable output including prompts |
| `--xlsx PATH` | Excel workbook: summary, daily timesheet, invoice |
| `--xlsx-detail` | workbook: add the agent/user hour breakdown and the token columns |
| `--html PATH` | standalone HTML report |
| `--rate N` / `--currency X` | invoice rate and currency |
| `--lang en\|zh` | output language (default `zh`; see **Language** above) |
| `--source claude\|codex\|pi\|antigravity\|auto` | which history format to read (default `auto` = all, including Cindy) |
| `--root PATH` / `--codex-root PATH` / `--pi-root PATH` / `--antigravity-root PATH` | replace discovery for that format; repeat to combine roots |
| `--cindy-root PATH` / `--no-cindy` | custom Cindy user-data roots / disable automatic Cindy discovery |
| `--include-background` | include automatic title and approval-check work, without user typing time |
| `--no-manual` | leave out the hand-logged work in `manual.jsonl` |
| `--client NAME` / `--title TEXT` | what the report says at the top |
| `--keep-outside-work` | count time this workspace's sessions spent in repositories outside it (default: dropped) |
| `--no-subprojects` | file every session under its session directory, without reading the repositories out of the transcript |
| `--no-cache` | recompute from what is on disk (loses pruned history — see attribution.md) |
| `--prune-missing` | **destructive**: drop archived sessions from the cache |
