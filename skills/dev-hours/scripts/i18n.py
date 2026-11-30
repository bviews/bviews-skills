#!/usr/bin/env python3
"""Bilingual (en / zh) strings for every user-facing output of dev-hours.

Code comments stay English; anything a user or a client reads goes through
`t(key, lang, **kw)` so the console report, the HTML report and the Excel
workbook can all be produced in either language. `week_span` lives here for the
same reason: how a week is written is something all three have to agree on.
"""
from datetime import datetime, timedelta

STRINGS = {
    # ---- console report (dev_hours.py) ----
    'con.header': {
        'en': 'Workspace: {scope} ({root_dir})  range: {since} ~ {until}',
        'zh': '工作区: {scope} ({root_dir})  统计范围: {since} ~ {until}',
    },
    'con.header.method': {
        'en': '(agent: gaps > {agent_gap}min = idle, not counted; user: global timeline, '
              'away > {user_gap}min counts max({away}min, typing estimate); every message counts '
              'at least its typing estimate at {typing}s/char)',
        'zh': '(Agent: 挂起>{agent_gap}min不计; 用户: 全局时间线, 离开>{user_gap}min记max({away}min,打字估算), '
              '每条消息保底按 {typing}s/字 估算打字时间)',
    },
    'con.header.pricing': {'en': 'Pricing source: {src}', 'zh': '定价来源: {src}'},
    'con.header.source': {
        'en': '{source}: {root} ({sessions} sessions, {excluded_background} background excluded)',
        'zh': '{source}: {root}（{sessions} 个会话，已排除 {excluded_background} 个后台辅助会话）',
    },
    'con.header.outside': {
        'en': 'Excluded: {h:.1f}h ({n} message(s)) spent in repositories outside this '
              'workspace -- that work belongs to whatever it was on (--keep-outside-work counts it)',
        'zh': '已排除: {h:.1f}h ({n} 条消息) 花在工作区之外的仓库上, 归属于它实际在做的项目'
              '(--keep-outside-work 可计入)',
    },
    'con.header.archived': {
        'en': 'History preserved: {n} session file(s) already pruned by Claude Code; the parsed '
              'records kept in the cache are still counted (--prune-missing drops them)',
        'zh': '历史保全: {n} 个会话文件已被清理, 沿用缓存中已解析的记录继续计入(--prune-missing 可清除)',
    },
    'con.header.nocache': {
        'en': 'Note: --no-cache only counts sessions still on disk; pruned history is excluded',
        'zh': '注意: --no-cache 只统计磁盘现存会话, 已被清理的历史会话不计入',
    },
    'con.since_last': {
        'en': 'Incremental: summaries already cover up to {day}; measuring from that day (inclusive)',
        'zh': '增量: 摘要已写到 {day}, 从该日(含)起统计',
    },
    'con.since_last.none': {
        'en': 'No summaries yet for this workspace -- first run, measuring everything on record',
        'zh': '本工作区还没有摘要 -- 首次统计, 走全量',
    },
    'con.sec.daily': {
        'en': '=== By day x project (agent hours: sum = parallel agents added up, dedup = wall clock; '
              'total = agent dedup U user) ===',
        'zh': '=== 按天 x 项目 (Agent 工时: 叠加=并行代理累加, 去重=墙钟; 总时长=Agent去重∪用户) ===',
    },
    'con.sec.project': {'en': '=== By project ===', 'zh': '=== 按项目汇总 ==='},
    'con.sec.model': {
        'en': '=== By agent and model (estimated at API list prices) ===',
        'zh': '=== 按 Agent 与模型汇总 (API 定价估算) ===',
    },
    'con.sec.week': {'en': '=== By week (starting Monday) ===', 'zh': '=== 按周汇总 (周一起始) ==='},
    'con.day.line': {
        'en': '{day}  total agent{a} (dedup{d}) / user{u} / hours{t}',
        'zh': '{day}  合计 Agent{a} (去重{d}) / 用户{u} / 总时长{t}',
    },
    'con.row': {
        'en': 'agent{a} (dedup{d}) / user{u} / hours{t}',
        'zh': 'Agent{a} (去重{d}) / 用户{u} / 总时长{t}',
    },
    'con.row.cost': {'en': ' / cost ${c:8.2f}', 'zh': ' / 成本 ${c:8.2f}'},
    'con.note.floating': {
        'en': '({h:.1f}h of the user hours was logged by hand without a time of day and is added '
              'on top of the union rather than merged into it -- give entries a start and an end '
              'to let them dedup)',
        'zh': '(其中 {h:.1f}h 是手工记录但只记了时长没记时段的人工工时, 无法参与去重, 按累加计入 '
              '-- 记录时给出起止时间即可去重)',
    },
    'con.logged.floating': {'en': '(no time of day)', 'zh': '(未记时段)'},
    'con.total': {'en': 'TOTAL', 'zh': '总计'},
    'con.note.dedup': {
        'en': '(the dedup / total columns are merged across projects on the TOTAL row, so they are '
              'smaller than the sum of the rows above)',
        'zh': '(去重/总时长口径在总计行跨项目合并, 会小于各项目之和)',
    },
    'con.slot.agent': {'en': 'agent ', 'zh': 'Agent'},
    'con.slot.user': {'en': 'user  ', 'zh': '用户 '},

    # ---- hand-logged work (sources/manual.py, log_hours.py) ----
    'm.kind.design': {'en': 'design', 'zh': '设计'},
    'm.kind.meeting': {'en': 'meeting', 'zh': '会议'},
    'm.kind.research': {'en': 'research', 'zh': '调研'},
    'm.kind.review': {'en': 'review', 'zh': '评审'},
    'm.kind.ops': {'en': 'ops', 'zh': '运维'},
    'm.kind.support': {'en': 'support', 'zh': '支持'},
    'm.kind.writing': {'en': 'writing', 'zh': '文档'},
    'm.kind.other': {'en': 'other', 'zh': '其他'},
    'log.added': {'en': 'logged {h:.2f}h on {project} ({date}{when}): {note}',
                  'zh': '已记录 {project} {date}{when} {h:.2f}h: {note}'},
    'log.removed': {'en': 'removed {id}', 'zh': '已删除 {id}'},
    'log.not_found': {'en': 'no entry with id {id}', 'zh': '没有 id 为 {id} 的记录'},
    'log.unknown_project': {
        'en': '{project!r} is not a project of this workspace (known: {known}); '
              'pick one of those, or pass --force to file it under a new name',
        'zh': '{project!r} 不是本工作区已知的项目(已知: {known}); 请从中选一个, 或加 --force 按新名字记录',
    },
    'log.overlap': {
        'en': 'warning: overlaps {id} ({slot} {kind}: {note}) -- the same work logged twice?',
        'zh': '警告: 与 {id} ({slot} {kind}: {note}) 时段重叠 -- 是不是同一件事记了两遍?',
    },
    'log.empty': {'en': 'no logged entries', 'zh': '没有手工记录的工时'},
    'con.usage': {
        'en': '{model}: {reqs}req  in {i} / out {o} / cache write {cw} / cache read {cr}  {cost}',
        'zh': '{model}: {reqs}req  in {i} / out {o} / 缓存写 {cw} / 缓存读 {cr}  {cost}',
    },
    'con.noprice': {'en': '[NO PRICE!]', 'zh': '[无定价!]'},
    'con.noprice.long': {
        'en': '[NO PRICE! check whether the LiteLLM price table lists this model yet]',
        'zh': '[无定价! 请检查 LiteLLM 定价表是否已收录该模型]',
    },
    'con.wrote': {'en': 'wrote {path}', 'zh': '已写入 {path}'},
    'con.earliest': {'en': '(earliest)', 'zh': '(最早)'},
    'con.latest': {'en': '(latest)', 'zh': '(最新)'},

    # ---- pricing source (dev_hours.py) ----
    'price.online': {'en': 'live (latest LiteLLM table)', 'zh': '在线(LiteLLM 最新)'},
    'price.cache': {'en': 'local cache ({age:.0f}h old)', 'zh': '本地缓存({age:.0f}h 前)'},
    'price.cache.stale': {'en': ' [warning: cache is stale]', 'zh': ' [警告: 缓存较旧]'},
    'price.fetch_failed': {'en': '{note}, fetch failed: {err}', 'zh': '{note}, 拉取失败: {err}'},
    'price.none': {
        'en': 'no pricing data (fetch failed: {err}, no local cache)',
        'zh': '无定价数据(拉取失败: {err}, 且无本地缓存)',
    },
    'price.builtin': {
        'en': 'built-in table only (fetch failed: {err}, no local cache) -- '
              'covers the gpt-5 family, other models show as unpriced',
        'zh': '仅内置定价表(拉取失败: {err}, 且无本地缓存) -- '
              '覆盖 gpt-5 系列, 其余模型显示为无定价',
    },

    # ---- shared report vocabulary (HTML + Excel) ----
    'r.title': {'en': '{scope} development hours', 'zh': '{scope} 开发工时报告'},
    'r.root_project': {'en': '{scope} root', 'zh': '{scope} 根目录'},
    'r.generated': {'en': 'generated {now}', 'zh': '生成于 {now}'},
    'r.pricing_source': {'en': 'pricing source: {src}', 'zh': '定价来源：{src}'},
    'r.period': {'en': 'Period', 'zh': '统计区间'},
    'r.workspace': {'en': 'Workspace', 'zh': '工作区'},
    'r.client': {'en': 'Client', 'zh': '客户'},
    'r.legend.agent': {'en': 'Agent hours', 'zh': 'Agent 工时'},
    'r.legend.user': {'en': 'User hours', 'zh': '用户工时'},
    'r.card.total': {'en': 'Billable hours', 'zh': '总时长'},
    'r.card.total.note': {
        'en': 'agent dedup U user, overlap counted once',
        'zh': 'Agent 去重 ∪ 用户，重叠只算一次',
    },
    'r.logged.floating': {'en': 'no time of day', 'zh': '未记时段'},
    'r.footnote.floating': {
        'en': '{h}h of the user hours was logged by hand without a time of day; it is added to the '
              'total rather than merged, so it may overlap other hours.',
        'zh': '其中 {h}h 人工工时是手工记录、只记了时长没记时段的，按累加计入总时长而非合并，'
              '可能与其他工时重叠。',
    },
    'r.card.agent_sum': {'en': 'Agent hours - sum', 'zh': 'Agent 工时 · 叠加'},
    'r.card.agent_sum.note': {'en': 'parallel agents added up', 'zh': '并行代理各自累加'},
    'r.card.agent_dedup': {'en': 'Agent hours - dedup', 'zh': 'Agent 工时 · 去重'},
    'r.card.agent_dedup.note': {'en': 'wall clock after merging', 'zh': '并行合并后的墙钟'},
    'r.card.user': {'en': 'User hours', 'zh': '用户工时'},
    'r.card.user.note': {'en': 'reading, thinking, typing, work logged by hand',
                         'zh': '阅读 · 思考 · 打字 · 手工记录的工作'},
    'r.card.cost': {'en': 'Estimated API cost', 'zh': 'API 成本估算'},
    'r.card.cost.note': {'en': 'equivalent cost at list prices', 'zh': '按 API 定价的等价成本'},
    'r.h.by_project': {'en': 'By project', 'zh': '按项目'},
    'r.h.by_model': {
        'en': 'By agent and model (estimated at API list prices)',
        'zh': '按 Agent 与模型（API 定价估算）',
    },
    'r.h.by_week': {'en': 'By week', 'zh': '按周'},
    'r.h.daily': {'en': 'Daily detail (newest first, timeline {a:02d}:00-{b:02d}:00)',
                  'zh': '每日明细（新→旧，时间轴 {a:02d}:00–{b:02d}:00）'},
    'r.col.project': {'en': 'Project', 'zh': '项目'},
    'r.col.date': {'en': 'Date', 'zh': '日期'},
    'r.col.weekday': {'en': 'Day', 'zh': '星期'},
    'r.col.week': {'en': 'Week', 'zh': '周'},
    'r.col.dist': {'en': 'Distribution', 'zh': '工时分布'},
    'r.col.agent_sum': {'en': 'Agent sum h', 'zh': 'Agent 叠加 h'},
    'r.col.agent_dedup': {'en': 'Agent dedup h', 'zh': 'Agent 去重 h'},
    'r.col.user': {'en': 'User h', 'zh': '用户 h'},
    'r.col.total': {'en': 'Billable h', 'zh': '总时长 h'},
    'r.col.cost': {'en': 'Cost', 'zh': '成本'},
    'r.col.agent': {'en': 'Agent', 'zh': 'Agent'},
    'r.col.model': {'en': 'Model', 'zh': '模型'},
    'r.col.requests': {'en': 'Requests', 'zh': '请求数'},
    'r.col.input': {'en': 'Input', 'zh': '输入'},
    'r.col.output': {'en': 'Output', 'zh': '输出'},
    'r.col.cache_write': {'en': 'Cache write', 'zh': '缓存写'},
    'r.col.cache_read': {'en': 'Cache read', 'zh': '缓存读'},
    'r.col.slots': {'en': 'Agent blocks', 'zh': 'Agent 时段'},
    'r.col.slots_user': {'en': 'User blocks', 'zh': '用户时段'},
    'r.col.slots_work': {'en': 'Working blocks', 'zh': '工作时段'},
    'r.col.delivered': {'en': 'Delivered', 'zh': '交付内容'},
    'r.col.refs': {'en': 'References', 'zh': '引用'},
    'r.col.rate': {'en': 'Rate', 'zh': '单价'},
    'r.col.amount': {'en': 'Amount', 'zh': '金额'},
    'r.total': {'en': 'Total', 'zh': '总计'},
    'r.dedup': {'en': 'dedup', 'zh': '去重'},
    'r.noprice': {'en': 'no price', 'zh': '无定价'},
    'r.agent.claude': {'en': 'Claude Code', 'zh': 'Claude Code'},
    'r.agent.pi': {'en': 'Pi', 'zh': 'Pi'},
    'r.agent.codex': {'en': 'Codex', 'zh': 'Codex'},
    'r.agent.antigravity': {'en': 'Antigravity', 'zh': 'Antigravity'},
    'r.agent.other': {'en': 'Other', 'zh': '其他'},
    'r.footnote.dedup': {
        'en': '* On the total row the dedup / billable columns are merged across projects '
              '(work done on two projects at once is counted once), so they are smaller than the '
              'sum of the rows. Billable hours = union of the deduplicated agent intervals and the '
              'user intervals: time spent watching the agent work is counted once.',
        'zh': '* 总计行的去重 / 总时长口径跨项目合并（多项目同时进行只算一份），因此小于各项目之和。'
              '总时长 = Agent 去重区间与用户区间的并集（人盯着 Agent 干活的重叠部分只算一次）。',
    },
    'r.footnote.total': {
        'en': '* On the total row the billable column is merged across projects (work done on two '
              'projects at once is counted once), so it is smaller than the sum of the rows.',
        'zh': '* 总计行的总时长口径跨项目合并（多项目同时进行只算一份），因此小于各项目之和。',
    },
    'r.footer': {
        'en': 'Method: agent hours cover every matching session or rollout timeline, including '
              'background or delegated work when it is recorded separately; '
              '"sum" adds up parallel agents (a measure of work performed), "dedup" merges parallel '
              'intervals (a measure of wall clock), gaps over {agent_gap} min count as idle. '
              'User hours come from a global cross-project message timeline (leaving for more than '
              '{user_gap} min earns a fixed credit; every message counts at least its typing estimate), '
              'together with work that touched no agent at all -- design sessions, meetings, calls -- '
              'written down by hand. '
              'Billable hours = the union of the deduplicated agent intervals and the user intervals. '
              'Cost = token usage deduplicated by requestId x the LiteLLM price table (on a subscription '
              'plan this is the equivalent API cost, not an invoice). Sources: Claude Code '
              'transcripts under ~/.claude/projects, Codex rollouts under '
              '~/.codex/{{sessions,archived_sessions}}, and the hand-logged entries in '
              '~/.dev-hours/<workspace>/manual.jsonl, via the dev-hours skill.',
        'zh': '口径：Agent 工时覆盖所有匹配的会话或 rollout 时间线，包含被单独记录的后台或委派任务；'
              '「叠加」= 并行代理各自累加（度量执行工作量），'
              '「去重」= 并行区间合并（度量墙钟占用），挂起 &gt;{agent_gap}min 不计；'
              '用户工时 = 跨项目全局消息时间线（离开 &gt;{user_gap}min 记补偿，含打字估算下限），'
              '外加未经过 Agent 的工作（设计、会议、通话等）手工记录的部分；'
              '总时长 = Agent 去重区间 ∪ 用户区间，即这段时间实际被占用的墙钟；'
              '成本 = 按 requestId 去重的 token 用量 × LiteLLM 定价表（实际为订阅套餐，此为等价 API 成本参考）。'
              '数据源：~/.claude/projects 下的 Claude Code 会话、'
              '~/.codex/{{sessions,archived_sessions}} 下的 Codex rollout，以及 '
              '~/.dev-hours/<workspace>/manual.jsonl 中的手工记录，由 dev-hours skill 生成。',
    },

    # ---- Excel workbook (export_xlsx.py) ----
    'x.sheet.summary': {'en': 'Summary', 'zh': '汇总'},
    'x.sheet.daily': {'en': 'Daily', 'zh': '每日明细'},
    'x.sheet.invoice': {'en': 'Invoice', 'zh': '对账单'},
    'x.invoice.hint': {
        'en': 'Edit the rate cell (B4) and every amount recalculates.',
        'zh': '改 B4 的单价，下面的金额会自动重算。',
    },
    'x.invoice.basis': {'en': 'Billing basis', 'zh': '计费口径'},
    'x.invoice.basis.total': {
        'en': 'Billable hours (agent dedup U user)',
        'zh': '总时长（Agent 去重 ∪ 用户）',
    },
    'x.invoice.line': {'en': 'Line item', 'zh': '项目'},
    'x.invoice.hours': {'en': 'Hours', 'zh': '工时'},
    'x.weekday': {
        'en': ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
        'zh': ['周一', '周二', '周三', '周四', '周五', '周六', '周日'],
    },
}


def t(key, lang='en', **kw):
    """Look up a string; unknown languages fall back to English."""
    entry = STRINGS[key]
    s = entry.get(lang) or entry['en']
    return s.format(**kw) if kw else s


def weekday_names(lang='en'):
    return STRINGS['x.weekday'].get(lang) or STRINGS['x.weekday']['en']


SOURCE_ORDER = {'claude': 0, 'codex': 1, 'pi': 2, 'antigravity': 3, 'other': 4}


def source_rank(model, sources=None, fallback_kind=None):
    """Sort rank for a model's runtime source(s), with legacy model-name fallback."""
    if sources:
        return min(SOURCE_ORDER.get(s, SOURCE_ORDER['other']) for s in sources)
    kind = fallback_kind(model) if callable(fallback_kind) else fallback_kind
    return SOURCE_ORDER.get(kind or 'other', SOURCE_ORDER['other'])


def week_span(week_start, lo=None, hi=None):
    """A week row's label, clipped to the range the report actually covers.

    A report for August opens on a Saturday, halfway through a week. Labelling
    that row "2026-07-27 ~ 08-02" claims five days the report never looked at,
    and the hours next to it -- one day's worth -- read as a week that barely
    happened. The label is clipped to what was measured, and a week the range
    clips down to a single day is written as that day.
    """
    start = datetime.strptime(week_start, '%Y-%m-%d')
    end = start + timedelta(days=6)
    if lo:
        start = max(start, datetime.strptime(lo, '%Y-%m-%d'))
    if hi:
        end = min(end, datetime.strptime(hi, '%Y-%m-%d'))
    if start >= end:
        return start.strftime('%Y-%m-%d')
    return '%s ~ %s' % (start.strftime('%Y-%m-%d'), end.strftime('%m-%d'))
