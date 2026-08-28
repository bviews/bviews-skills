# bviews-skills

给用 Claude Code 干活、事后还得跟人交代的开发者写的 skill。

[English](README.en.md) | 中文

| Skill | 干什么的 |
|---|---|
| [dev-hours](skills/dev-hours) | 从 Claude Code 和 Codex 的 session 记录里算出工时和 token 成本，直接生成能发给客户的工时明细。 |

---

## dev-hours

月底客户问这个月的钱花在哪了。你手上有一堆 commit、对某个周二的模糊印象，以及"那个功能大概花了……四小时？十一小时？"。计时器解决不了，没人记得按开始，何况一半时间是在盯着 Agent 干活。

转录里其实都记着。每条消息、每个工具返回都带时间戳。你问一句工时，它按天、按项目算给你，顺带把当天交付了什么写清楚。

![报告样例](docs/screenshots/report.zh.png)

示例同时包含 Claude Code 与 Codex，报告会在模型表和每日明细里直接标出来源。

## 安装

**环境**：Python 3.9+（macOS 和 Linux 自带）。要导 Excel 的话额外 `pip install openpyxl`。

### 方式一：一条命令（推荐）

```bash
npx skills add bviews/bviews-skills
```

装到你正在用的 Agent 里——Claude Code、Cursor、Codex 都支持。加 `-g` 就是装成全局的，不用每个项目装一遍。

### 方式二：Claude Code 插件市场

在 Claude Code 里执行：

```
/plugin marketplace add bviews/bviews-skills
/plugin install dev-hours@bviews-skills
```

也可以 `/plugin` → **Browse and install plugins** → **bviews-skills** → **dev-hours**。
以后更新：`/plugin` → **Marketplaces** → **bviews-skills** → **Update marketplace**。

### 方式三：直接让 Agent 装

> 帮我装一下 github.com/bviews/bviews-skills 里的 skill

## 怎么用

`cd` 到要统计的项目目录，用大白话问就行。在哪个目录问就统计哪个目录：当前目录连同它下面所有子目录。在 `~/work/acme` 下问，出来的就只有 Acme 这摊活。

> 统计一下我上周在这个项目上的工时

> 导一份三月的 Excel 工时表给客户，时薪 600

> 出一份这个月的 HTML 报告，把每天交付了什么也写上

> 这个项目的 API 成本花了多少

Codex 或 Claude Code 会跑统计、读那段时间的 prompt 归纳出每天交付了什么，再把文件给你。交付说明会存下来，下个月再统计，写过的日期直接复用，不会重写一遍。

它要是没自己认出来，点名也行——"用 dev-hours 统计上周"。

### 能拿到什么

| 产出 | 什么时候要 |
|---|---|
| 对话里直接答 | "这个功能花了多久"——按天按项目的工时，带具体工作时段 |
| Excel 表格 | 要发客户对账、开票；汇总页按 Agent 与模型拆分成本 |
| HTML 报告 | 给客户一个能打开的链接，或者自己留档的月度总结 |

表格有三个 sheet：**汇总**（总工时和成本，再按项目、按周、按 Agent 与模型拆开）、**每日明细**（一行一个「日期 × 项目」，带工作时段、交付内容、issue 链接）、**对账单**（工时 × 可编辑的时薪单元格，金额是活公式，客户能自己看总额怎么来的）。

![每日明细 sheet](docs/screenshots/workbook-daily.zh.png)

用假数据生成的[样例报告](examples/report.zh.html)和[样例表格](examples/hours.zh.xlsx)放在 [`examples/`](examples) 里，同目录下还有英文版。

### 四个数，因为"花了多久"本来就不止一个答案

代码是 Agent 敲的，工时这件事就分岔了：

| 口径 | 含义 | 用来说明 |
|---|---|---|
| **Agent 工时 · 叠加** | 并行的代理各自累加，5 个代理跑 1 小时算 5 小时 | 干了多少活 |
| **Agent 工时 · 去重** | 同样这些区间合并，那 1 小时就是 1 小时 | 机器占了多久墙钟 |
| **用户工时** | 你自己的时间：读输出、拿主意、review、打字 | 人的投入不是凭空说的 |
| **总时长** | Agent 去重区间和用户区间的并集，盯着 Agent 干活的那段只算一次 | **报价和对账用这个** |

只报叠加口径是虚高，只报自己打字的时间又太亏。四个数一起给，客户问"两小时的活怎么算了六小时"的时候你有得说。

阈值和细节在 [`references/metrics.md`](skills/dev-hours/references/metrics.md)。

## 配置

跟个人和客户相关的东西全在配置文件里，skill 本身没有硬编码。把 [`config.example.json`](skills/dev-hours/config.example.json) 复制成 `~/.dev-hours/config.json`（全局），或者放到项目目录下叫 `.dev-hours.json`（一个客户一份）：

```json
{
  "lang": "zh",
  "timezone": 8,
  "client": "某某科技",
  "currency": "CNY",
  "rate": 600,
  "issue_repos": { "default_owner": "your-org", "map": { "ops-tools": "your-org/ops" } },
  "thresholds": { "agent_gap_max": 600, "user_gap_max": 900 }
}
```

- `lang`——`zh`（默认）、`en`，或者 `auto`（跟系统 locale）。不写的话，skill 会跟着你跟它说话的语言走。
- `client`、`currency`、`rate`——报告抬头和对账单上的信息。
- `issue_repos`——转录里出现的 issue 编号属于哪个仓库，好让"#412"变成具体功能名而不是一个数字。
- `thresholds`——按自己的干活方式调：构建等得久、打字慢、对"这会话算挂起了"的判断不一样。同一个项目周期里别来回改，改了历史数字也跟着变。

单次要什么直接说也行——"这份出英文的，时薪按 85 美元"，skill 会只对这一次生效。

## 数据从哪来，又去哪

- **读** `~/.claude/projects/**/*.jsonl` 和 `~/.codex/{sessions,archived_sessions}/**/*.jsonl`，
  也就是 Claude Code 和 Codex 本来就在你机器上写的会话记录。两边默认都读，按项目合并；
  `--source claude|codex` 可以只看其中一个。
- **写** `~/.dev-hours/<工作区>/`，一份解析缓存加你的每日交付说明。
- **不往任何地方发数据**。唯一的联网是拉 [LiteLLM 公开定价表](https://github.com/BerriAI/litellm)，好让新上线的模型也能算对价钱；`DEV_HOURS_NO_PRICING=1` 可以连这一步也关掉。

缓存同时也是存档。两个 Agent 都会过期清理老转录，清掉之后这份缓存就是仅剩的记录，所以文件没了的会话仍然照常计入，不会让上个月的工时凭空归零。

它也不会拿别人的活给你充数：交付说明只能来自你自己的转录，不许去扫仓库的 commit 和 PR 来"补全"。规则写在 [`references/attribution.md`](skills/dev-hours/references/attribution.md)。

## 它做不到的事

- 时间是从时间戳推出来的，不是盯着你看出来的。洗澡时想通的方案、纸上读的需求、在群里吵的那半小时，它都看不见。
- 成本是等价 API 成本。用订阅套餐的话那不是你付的钱，但它能说明这张账单背后机器干了多少活。
- 按固定时区切天（配置里的 `timezone`），过了零点的活会算到第二天。
- 定价表里查不到的模型会被标出来，不会按 0 算——报告里如实说一句，而不是悄悄少算。

## 开发

统计逻辑在 `skills/dev-hours/scripts/dev_hours.py`，需要放进 cron 或 CI 的话它也能独立跑（`--json` `--xlsx` `--html` `--help`）。

```bash
python3 -m unittest discover -s tests
```

测试会造一棵时间戳已知的假转录树，验算并行 subagent、被清理的历史、重试去重、阈值这些逻辑，最后把两种交付物都渲染一遍。

## License

MIT，见 [LICENSE](LICENSE)。
