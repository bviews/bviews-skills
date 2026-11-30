"""Session sources.

Each module in here knows how one coding agent stores its session history and
normalises it into the single record shape the rest of dev-hours consumes:

    {'events': [[ts_iso, is_human, human_text_or_None], ...],
     'usage':  [[req_key, ts_iso, model, input, output, c5m, c1h, cache_read], ...]}

A source module exposes:

    NAME            'claude' | 'codex' | 'pi' | 'antigravity'
    PARSE_VERSION   bumped when parse() changes meaning, so cached records
                    from an older version are recomputed
    DEFAULT_ROOT    where that agent keeps its history
    iter_sessions(root, root_dir, prefix) -> [(path, project, is_subagent)]
    parse(path, is_subagent=False) -> the record above

Parsed records also carry `dirs` (interned working-directory hints) and
`background` (automatic titles/approval checks). `discovery.py` finds all local
roots independently of the active harness. Session copies are selected once by
the caller, while different runtimes retain independent agent timelines.
"""
