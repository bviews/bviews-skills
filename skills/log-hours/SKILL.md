---
name: log-hours
description: Log work that no coding agent saw — a design session in Claude Design or Figma, a meeting, a client call, reading a spec, ops done by hand — so dev-hours counts it with the rest. Use when the user says 记一下工时 / 补录工时 / 记个会 / 今天下午在 Claude Design 做了两小时设计 / log two hours of design / I was in a meeting from 2 to 3, or asks to list or remove logged entries. Not for measuring or reporting hours — that is dev-hours.
---

# Log hours

dev-hours measures time from agent transcripts. Work that never touched an
agent leaves none, so it is written down here, one entry per stretch, into
`~/.dev-hours/<workspace>/manual.jsonl`. dev-hours reads that file on every run
and counts the entries as **user hours**, alongside the time it measures from
the person's own messages — it is the same person doing the same kind of work,
so it gets no column of its own. An entry with a start and an end merges with
the intervals around it, so a meeting held while a subagent kept running is one
hour, not two.

The script lives with dev-hours: `{skill}/../dev-hours/scripts/log_hours.py`
(`{skill}` is the directory this SKILL.md lives in; if that path does not
exist, `~/.claude/skills/dev-hours/scripts/log_hours.py`). Call it `LOG` below.

## Workspace

**The current directory is the workspace**, exactly as for dev-hours: the entry
is filed under `~/.dev-hours/<basename of cwd>/`. If the user is clearly
talking about a different workspace ("记到 RiverTeam 里"), pass `--root-dir`
with that directory rather than cd-ing.

## Turning a sentence into an entry

`$ARGUMENTS` is the user's sentence, e.g. 今天下午两点到四点在 Claude Design
做 qagent-desktop 的设置页. Extract:

| Field | From | Rule |
|---|---|---|
| `--date` | 今天 / 昨天 / 周二 / 9月16日 | `today`, `yesterday`, or `YYYY-MM-DD`. Resolve weekdays with `date` in the configured timezone (`~/.dev-hours/config.json`, default UTC+8). Default: today. |
| `--start` / `--end` | 两点到四点, 14:00–16:00, 下午三点开始开了一小时 | `HH:MM` 24-hour. "下午两点" is 14:00. A start plus a duration is a start and an end. **Prefer this form**: it lets the hours deduplicate against agent time. |
| `--minutes` | 两个小时, 45 分钟 — no time of day | Only when the user really cannot say when. Counted, but added on top rather than merged; say so in the confirmation. |
| `--project` | the repository name, or a product name that maps to one | Must be a name `LOG projects` prints. See below. |
| `--kind` | what the work was | `design` `meeting` `research` `review` `ops` `support` `writing` `other` |
| `--note` | the rest of the sentence | One line, delivery-oriented: "设置页设计（Claude Design）", "与客户确认充值流程需求". Not "worked on stuff". |
| `--ref` | an issue/PR/doc link the user gave | `LABEL=URL`, repeatable. Only what the user actually named. |

Do not invent what is not there: no time of day → `--minutes`; no duration at
all → ask. Everything else has a sensible default.

## Steps

1. Run `python3 LOG projects` to see the names the workspace files hours under.
   Match the user's wording to one of them (qagent 桌面端 → `qagent-desktop`,
   "管理后台" → whichever repository that is in this workspace). If nothing
   matches and it is not obvious, ask — an unknown name would open a new row on
   the invoice. Use `--force` only when the user confirms the new name.

2. Add the entry:

   ```bash
   python3 LOG add --date today --start 14:00 --end 16:00 \
       --project qagent-desktop --kind design --note "设置页设计（Claude Design）"
   ```

   Several stretches in one sentence ("上午开会一小时，下午做了两小时设计") are
   several entries: one `add` each.

3. Read the output. `logged 2.00h on qagent-desktop (…)` is the confirmation.
   A `warning: overlaps m-…` line means an entry on the same project already
   covers that time — tell the user which one and ask whether this is a
   duplicate before adding more; the entry has already been written, so if it
   was a duplicate remove it (`python3 LOG remove <id>`).

4. Confirm in one line: what was logged, on which project, and how it will be
   counted (merged into the user hours, or added on top when no time of day was
   given). Mention that dev-hours will count it under that day, as user hours
   like the rest of the person's own work, the next time it runs. Do not run
   dev-hours unless asked.

## Listing and removing

- "这周记了什么" → `python3 LOG list --since <monday>` and present the lines
  as a short table (date, time, project, kind, note).
- "把那条删掉" → find the id with `list`, then `python3 LOG remove <id>`. Never
  edit or truncate `manual.jsonl` by hand from here; `remove` is the only
  deletion path.
- Wrong project or time on an existing entry → `remove` it and `add` it again.

## Rules

- **The user's word is the record.** Do not look up calendars, recordings or
  chat logs to fill in a time the user did not give; ask instead.
- **One project per entry.** A meeting about two projects is two entries, or
  one under the workspace root (`(root)`) if it genuinely belongs to neither.
- **Never touch `events-cache.json` or `summaries.json`.** They belong to
  dev-hours.
