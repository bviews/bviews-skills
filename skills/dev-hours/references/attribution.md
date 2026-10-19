# Attribution and history

Three ways a timesheet stops being trustworthy: it counts work that was not
yours, it files your work under the wrong project, or it quietly loses work that
was. All three are avoidable.

## Never bill someone else's work

The hours themselves are safe: they come from the transcripts on this machine, so
they can only be yours. The risk is in the **summaries** — it is tempting to look
up "what shipped that day" in the repository and write that down. A repository
contains everyone's work.

- **Transcripts are the only source.** Features, issue and PR numbers in a summary
  must come from the user prompts and agent output in the `--json` payload.
  Do **not** use `gh pr list`, `gh issue list`, `git log` or `gh search` to fill in
  the day. Those list all collaborators, so they will pull in other people's work.
- **`gh` is for looking up a number you already have**: `gh issue view <n>`,
  `gh pr view <n>`. The number has to appear in a transcript first.
- **Check the author when unsure**: compare
  `gh pr view <n> --repo <repo> --json author,title` against
  `gh api user --jq .login`. Not you → not in the summary, not in the references.
- **Commits likewise**: only commits whose author matches `git config user.email`
  *and* whose date falls inside the range.
- **"Not the author" does not mean "I helped".** Check the transcript first, the
  author second. A number or branch that never appears in any transcript has
  nothing to do with this timesheet — delete it, do not invent a story about
  having reviewed or merged it. If it does appear in a transcript but somebody
  else authored the PR, write only the part these sessions actually delivered.
- When in doubt, **write less**. A missing bullet is cheaper than a bullet that
  claims a teammate's work.

### Auditing summaries you already wrote

Older entries in `summaries.json` may predate these rules. Check every PR
reference against its author, and look up the suspicious ones in the transcripts:
if the branch name and the author never appear in any session, the entry was
scraped from the repository rather than observed, and both the reference and the
sentence it supports should go.

```bash
me=$(gh api user --jq .login)
python3 -c "
import json,os,re,sys
s=json.load(open(os.path.expanduser('~/.dev-hours/<workspace>/summaries.json')))
for d in sorted(s):
    for p,v in s[d].items():
        for _,u in v.get('refs',[]):
            m=re.match(r'https://github.com/([^/]+/[^/]+)/pull/(\d+)',u)
            if m: print(d,p,m.group(1),m.group(2),sep='\t')
" | while IFS=$'\t' read -r day proj repo num; do
  a=$(gh pr view "$num" --repo "$repo" --json author --jq .author.login 2>/dev/null)
  [ "$a" != "$me" ] && echo "suspicious: $day $proj $repo#$num author=$a"
done

# then look the suspicious ones up in the transcripts -- both agents
{ find ~/.claude/projects -maxdepth 1 -type d -name '*<workspace>*' -print0 \
    | xargs -0 -I{} find {} -name '*.jsonl'
  find "${CODEX_HOME:-$HOME/.codex}/sessions" "${CODEX_HOME:-$HOME/.codex}/archived_sessions" \
    -name '*.jsonl' 2>/dev/null
} | xargs grep -l '<branch-or-author>' | wc -l
```

The Codex half is not filtered by workspace — its rollouts are stored by date,
and the `cwd` lives inside the file — so it looks across every project. For this
check that is the safe direction: a hit still has to be read to see whether it is
your session.

A hit count of zero means it never entered your sessions.

## Never file work under the wrong project

Hours are attributed by the repository a session worked in — read out of the
transcript, not guessed from the directory the session was started in, so a
workspace that merely holds several repositories is split between them instead of
collapsing into one "root" row. Summaries follow the same rule, or the report
contradicts itself: one project carries text about work it has no hours for,
while the project that does the work shows hours with nothing written under them.

- **Every project with hours that day gets an entry.** `days[<date>]` in the
  `--json` payload is the checklist — not the projects that happen to be
  interesting, all of them.
- **A `<workspace> root` row is real.** It is the work that pointed at no
  repository — a session in the workspace root itself. Do not reassign it to
  whichever repository looks plausible; write its summary under the root, or
  leave it empty.
- **Work done in a repository outside the workspace is not counted at all**, so
  it gets no summary here either. When hours disappear from a day you already
  wrote up, that is usually why: check `outside_hours`, then move the sentences
  that described the outside work out of this workspace's store rather than
  reattaching them to a project that did not do them.
- **Follow the numbers, not the session.** Hours go where the work happened, so
  a session opened in A that spent the afternoon editing B shows hours under B —
  and B needs the summary. Check `days[<date>]` rather than assuming the project
  you remember driving from.
- **Shipping into another repository is not working in it.** A session in A that
  opens an issue and lands a PR in repository B, without touching B's checkout,
  is A's delivery: write it under A and reference B's issue/PR. The hours agree,
  because reading and `git -C` leave no trace — only an edit or a `cd` moves
  them.
- The reverse mistake is the same one: reading an issue from another repository
  as background does not make it that day's delivery, in either project.

Listing the gaps is mechanical, so check rather than trust:

```bash
python3 - <<'PY'
import json, os
# the --json payload of the run you just did, and the summary store
days = json.load(open('report.json'))['days']
sm = json.load(open(os.path.expanduser('~/.dev-hours/<workspace>/summaries.json')))
for day in sorted(days):
    for proj, v in days[day].items():
        if v['total_hours'] >= 0.05 and proj not in sm.get(day, {}):
            print('no summary: %s %s (%.2fh)' % (day, proj, v['total_hours']))
PY
```

## An issue number in a transcript is not proof of work

The rule "numbers must come from the transcripts" keeps other people's work out.
It does not, on its own, keep *stale* work out.

`dev-hours` reads `summaries.json` to reuse existing entries, so every reference
already stored there is echoed into that day's transcript. Any later run that
harvests issue and PR numbers out of transcripts will find them again, and the
day dev-hours ran will look like the day all of that history shipped. The error
feeds itself: written down once, it is echoed again on the next run.

Observed in the wild: eight issue/PR numbers scraped out of a workspace-root
transcript, all of them replayed history, none of them touched that day. The
whole day's real work was a report and a local environment fix.

So a number found in a transcript is a candidate, not a fact. Confirm against
what the person actually asked for and what the agent actually did — the user
prompts and the agent's own output — before it earns a place in a summary. The
same caution applies to any command that replays stored context.

## Never lose hours you already reported

Coding agents prune old transcripts. A file being gone does not mean the work never
happened. The rule: **what has already been measured can be replaced by a new
calculation, never erased by an absence of data.**

- **The numbers**: `dev_hours.py` handles this, for both Claude Code and Codex. A
  transcript that is still on disk and changed gets reparsed; one that has been
  pruned keeps its cached record and keeps counting. Cache entries written before
  Codex support existed are read as Claude Code records and keep counting too, and
  a source whose home directory is missing from this machine still contributes its
  archived history. A Codex rollout that Codex moved from `sessions/` into
  `archived_sessions/` is recognised as the same session by its filename, so it is
  counted once, not twice. It prints `history preserved: N session file(s)…` when that
  happens, so rerunning the same range never zeroes out a past day.
- **Do not reach for `--no-cache`.** It recomputes from what is on disk only, so
  pruned sessions vanish from that run. (It does not write back, so the archive
  survives — but the report you just produced is short.) Use it only to check a
  suspected cache bug, and compare against the default run.
- **`--prune-missing` is destructive**: it permanently deletes the archived
  entries. Only when the user explicitly asks for a cleanup.
- **Summaries**: merge by date and project. No material for a day this time
  (history pruned) → keep the existing text. Material this time → overwriting that
  day's entry is fine.
- **Published reports**: keep the same URL when updating. If a regenerated report
  covers noticeably fewer days than the last one, find out why before replacing
  it — do not overwrite a delivered report with a thinner one.
