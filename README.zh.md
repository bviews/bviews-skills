# bviews-skills

给用 Claude Code 干活、事后还得跟人交代的开发者写的 skill。

[English](README.md) | 中文

| Skill | 干什么的 |
|---|---|
| [dev-hours](skills/dev-hours) | 从 Claude Code 的 session 转录里算出工时和 token 成本，直接生成能发给客户的工时明细。 |

---

## dev-hours

**为什么写它。** 月底客户问这个月的钱花在哪了。你手上有一堆 commit、对某个周二的模糊印象，以及"那个功能大概花了……四小时？十一小时？"。计时器解决不了，没人记得按开始，何况一半时间是在盯着 Agent 干活。

转录里其实都记着。每条消息、每个工具返回都带时间戳。dev-hours 把它们读出来，按天、按项目算成数字，再顺手把当天交付了什么写清楚。

![报告样例](docs/screenshots/report.zh.png)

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

阈值和细节在 [`skills/dev-hours/references/metrics.md`](skills/dev-hours/references/metrics.md)。

### 上手

有 Python 3.9+ 就行，Excel 导出需要 `openpyxl`。

```bash
git clone https://github.com/bviews/bviews-skills.git
cd <你要统计的项目目录>
python3 ~/bviews-skills/skills/dev-hours/scripts/dev_hours.py --since 2026-03-01 --slots
```

在哪个目录跑就统计哪个目录：当前目录连同它下面所有子目录的 session。在 `~/work/acme` 下跑，出来的就只有 Acme 这摊活。

```bash
# Excel 工时表 + 对账单，时薪 600
python3 .../dev_hours.py --since 2026-03-01 --until 2026-03-31 --xlsx 三月.xlsx --rate 600 --currency CNY

# 单文件 HTML 报告
python3 .../dev_hours.py --since 2026-03-01 --html 三月.html

# 机器可读，附带每天的 prompt 素材
python3 .../dev_hours.py --since 2026-03-01 --json > 三月.json
```

输出默认中文，要英文版加 `--lang en`。当成 skill 用的时候，配置里没写死 `lang` 的话，Claude 会跟着你跟它说话的语言走。

### 当成 Claude Code skill 用

脚本能算数，但算不出"这天交付了什么"。这句话得有人读完当天的 prompt 才写得出来，也正是 skill 存在的意义。

```bash
# 方式一：软链接
ln -s "$PWD/bviews-skills/skills/dev-hours" ~/.claude/skills/dev-hours

# 方式二：装成插件
/plugin marketplace add bviews/bviews-skills
/plugin install dev-hours@bviews-skills
```

然后在项目目录里直接说：

> 统计一下我上周在这个项目上的工时，导一份 Excel 给客户。

Claude 会跑脚本、把每天的交付说明写进 `~/.dev-hours/<工作区>/summaries.json`、再把表格给你。下个月再统计，已经写过的日期直接复用，不会重写一遍。

写交付说明有一条硬规矩：只写交付了什么，不写怎么干的。worktree、subagent、code review、rebase 这些词不该出现在客户看的文件里。

### 表格里有什么

| Sheet | 内容 |
|---|---|
| 汇总 | 总工时和成本，然后按项目、按周、按模型拆开 |
| 每日明细 | 一行一个「日期 × 项目」：工时、成本、当天实际的工作时段、交付了什么、相关 issue/PR 链接 |
| 对账单 | 工时 × 时薪，时薪是可编辑单元格，金额是活的公式，客户能自己看总额怎么来的 |

![每日明细 sheet](docs/screenshots/workbook-daily.zh.png)

### 配置

跟个人和客户相关的东西全在配置文件里，代码里没有硬编码。把 [`skills/dev-hours/config.example.json`](skills/dev-hours/config.example.json) 复制成 `~/.dev-hours/config.json`（全局），或者放到项目目录下叫 `.dev-hours.json`（一个客户一份）：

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

`lang` 可以填 `zh`（默认）、`en`，或者 `auto`（跟系统 locale）。这里写死了，skill 就不再跟对话语言走。

`thresholds` 是按自己的干活方式调的：构建等得久、打字慢、对"这会话算挂起了"的判断不一样，都在这里改。同一个项目周期里别来回改，改了历史数字也跟着变。

每个键也都有对应的命令行参数（`--lang` `--rate` `--currency` `--client` `--tz` `--title`）。

### 数据从哪来，又去哪

- **读** `~/.claude/projects/**/*.jsonl`，也就是 Claude Code 本来就在你机器上写的转录。
- **写** `~/.dev-hours/<工作区>/`，一份解析缓存加你的每日说明。
- **不往任何地方发数据**。唯一的联网是拉 [LiteLLM 公开定价表](https://github.com/BerriAI/litellm)，好让新上线的模型也能算对价钱；`DEV_HOURS_NO_PRICING=1` 可以连这一步也关掉。

缓存同时也是存档。Claude Code 会过期清理老转录，清掉之后这份缓存就是仅剩的记录，所以文件没了的会话仍然照常计入，不会让上个月的工时凭空归零。只有显式 `--prune-missing` 才会删掉它们。

### 它做不到的事

- 时间是从时间戳推出来的，不是盯着你看出来的。洗澡时想通的方案、纸上读的需求、在群里吵的那半小时，它都看不见。
- 成本是等价 API 成本。用订阅套餐的话那不是你付的钱，但它能说明这张账单背后机器干了多少活。
- 按固定时区切天（配置里的 `timezone`），过了零点的活会算到第二天。
- 定价表里查不到的模型会标 `[无定价!]`，不会按 0 算。报告里如实说一句，别自己猜单价。

### 跑测试

```bash
python3 -m unittest discover -s tests
```

测试会造一棵时间戳已知的假转录树，验算并行 subagent、被清理的历史、重试去重、阈值这些逻辑，最后把两种交付物都渲染一遍。

## License

MIT，见 [LICENSE](LICENSE)。
