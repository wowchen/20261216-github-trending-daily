# 热榜日报 · GitHub Trending Daily

> 每天，看见开源世界正在流行什么。

一个「打开 DSH 就自动工作」的 GitHub 热榜档案项目：当天榜单从 GitHub Trending 直采，缺失的历史日期由 [furkankoykiran/awesome-trending-repos](https://github.com/furkankoykiran/awesome-trending-repos) 补齐；把全部日期汇总、按项目去重，持续追踪每个工程最近一次被观测到的 Star 与历史变化，并用零依赖中文静态站呈现。网页默认深色主题；每个项目在原始英文简介之外，还配有结合 README 整理的白话中文介绍，不熟悉编程也能快速看懂。

- **在线站点**：<https://wowchen.github.io/20261216-github-trending-daily/>
- **代码与数据仓库**：<https://github.com/wowchen/20261216-github-trending-daily>
- **统计截至**：以[页面视图元信息](data/views/meta.json)的 `lastDate`（由 `data/manifest.json` 全量重算）为准，页面会自动读取，无需手工改数字。

## 一分钟看懂

| 页面 | 作用 |
|---|---|
| [首页 index.html](index.html) | 今日榜单、语言环形图、近 30 天热度柱状图、关键统计、今日变化摘要；工程图谱随滚动懒加载并按页取数 |
| [每日详情 day.html](day.html) | 日期档案：一个日期切换器同时承载「当日榜单」与「当日增量」两个视图，完整榜单、统计、语言分布、来源与校验值 |
| [项目档案 repo.html](repo.html) | 单个工程的档案视图：最近观测、首次/上次/累计变化、历史折线图和全部上榜记录（只取该项目的视图分片） |
| [增量记录 changes.html](changes.html) | 旧链接兼容页（`noindex`），自动跳转到 `day.html?date=…#changes`；增量内容已合并进日期档案 |
| 静态项目页 `p/{owner}/{name}/` | 构建时预渲染的独立项目页，无 JS 也可阅读；含中文介绍、英文原简介、轨迹 SVG、历史表格与 JSON-LD |
| 静态日期页 `d/YYYY-MM-DD/` | 构建时预渲染的独立日期页，包含当日榜单与增量，可被搜索收录、直接分享 |
| Feed 与导出 | `feed.xml`（RSS）、`feed.json`（JSON Feed）、`sitemap.xml`、`exports/projects.csv`、`exports/projects.ndjson`、`exports/observations.ndjson` |

站点使用纯 HTML / CSS / JavaScript，无 CDN、无外部字体、无前端构建、无追踪脚本；**默认深色主题**，仍可手动切换浅色/深色并记住选择，手机与桌面均适配。每个项目同时展示中文介绍与原始英文简介：中文介绍结合上游原文与 GitHub README 整理成面向零基础读者的大白话，英文原文完整保留。界面、注释、提示与统计口径均为中文。

## 页面视图、懒加载与静态化

页面不再各自下载整库 JSON，而是由聚合阶段确定性地生成「页面视图」：

- `data/views/home.json`：首页首屏所需的今日榜单、今日增量、30 天趋势、聚合元信息与当日项目介绍（约 16 KB 原始）。
- `data/views/projects-index.json` + `projects-text.json` + `projects/page-001.json`：工程图谱首屏只取第 1 页 24 条；滚动到该区才请求索引，搜索/排序/加载更多时才取完整中文+英文文本语料。
- `data/views/day/YYYY-MM-DD.json`（及 `latest.json` 别名）：日期档案的当日榜单、增量、该日相关项目介绍与日期列表合一。
- `data/views/repo/{owner}__{name}.json`：项目档案只取自己的元数据、观测序列与介绍（中位数约 2 KB 原始）。
- 每次 `aggregate`/`sync` 同时写出 `p/`、`d/` 静态页面、`feed.*`、`sitemap.xml`、`robots.txt` 与 `exports/` 导出；旧 `changes.html` 是生成的跳转别名。
- `verify` 不仅重算校验派生表，也逐字节校验全部页面视图、静态页、Feed、站点地图与导出文件；所有文件均可由事实数据重算，不手工编辑。
- 性能预算由 [automation/tests/test_views.py](automation/tests/test_views.py) 的 `PayloadBudgetTests` 与 README 下方的浏览器验证保证：首屏不加载全局 `intros.json`/`latest.json`/`series.json`/`manifest.json`。

### 优化后线上实测（2026-12-17，经本机代理访问 GitHub Pages）

| 页面 | 优化前资源传输（gzip wire） | 优化后资源传输（gzip wire） | 说明 |
|---|---:|---:|---|
| 首页首屏 | 516.8 KB | **36.4 KB** | 只请求 `app.js`、`styles.css`、`data/views/home.json`（6.2 KB wire）；约 14 倍下降 |
| 首页滚动到工程图谱 | 516.8 KB | **68.8 KB** | 懒加载 `projects/page-001.json` + `projects-index.json` 后；完整文本语料仅在搜索/排序/加载更多时再取 |
| 日期档案（原每日详情/增量） | 352.4 KB | **36.2 KB** | 两个旧页面合并为同一视图，只请求 `data/views/day/*.json`（6.0 KB wire） |
| 项目档案 | 659.2 KB | **31.4 KB** | 只请求 `data/views/repo/*.json`（1.3 KB wire）；数据层从 630 KB 降至 1.3 KB |
| 静态项目页 / 静态日期页 | — | **约 12 KB 资源 + HTML** | 不需要 `app.js`，无 JS 即可阅读；只加载公共样式表 |

绝对耗时取决于网络（本地代理环境下的 FCP 约 1.6–3.5 秒）；上表字节数是确定性测量。

## 中文介绍：让小白也能看懂

全站所有展示具体项目简介的地方——[首页](index.html) 的今日热榜/今日领涨/工程图谱、[每日详情](day.html)、[项目档案](repo.html)、[增量记录](changes.html)——都会先显示一段白话中文介绍，再以“英文原简介”标出原始英文描述。搜索框也支持用中文介绍里的关键词查找项目。

- 中文介绍保存在 [data/projects/intros.json](data/projects/intros.json)，以 `owner/name` 小写为键；每条记录保留所用 README 的路径、链接、SHA-256 与生成模型/时间，便于追溯。
- 中文介绍是辅助阅读层，**不修改不可变的每日快照，也不改变任何统计口径**。原始英文简介仍完整保存在每日快照与聚合表中。
- 生成入口是 [automation/run.py](automation/run.py) 的 `intros` 命令，只补全缺失条目；`--refresh` 重建全部，`--limit N` 限制数量，`--keys owner/name,owner2/name2` 只处理指定项目，`--api-key-file` 从文件读密钥。模型接口需兼容 OpenAI Chat Completions（例如火山方舟）：

```powershell
$env:INTRO_BASE_URL = "https://ark.cn-beijing.volces.com/api/coding/v3"
$env:INTRO_MODEL = "deepseek-v4-1-flash-economy-261017"
$env:INTRO_API_KEY = "<你的密钥，不要写进仓库>"
python automation\run.py intros --workers 6 --json
```

- **自动补全（两台机器统一）**：在 DSH 中只要本机模型桥健康，同步脚本默认自动补全，**不需要每台机器手工创建开关文件**；本地 `.state/intro-config.json` 只用于显式关闭（`enabled: false`）或覆盖参数。没有 DSH 的独立 CLI 仍可创建该文件并设置 `enabled: true`、主通道凭证或仅配置可用回退。补全发生在**榜单数据先提交并推送之后**：自动模式默认每次最多补 20 条、2 并发，只补缺失或过期的工程并追加独立提交，模型限流、超时或不可用不会阻塞当日榜单上线。状态摘要记录 `intros.enabled/generated/remaining/reason`；未启用且仍有缺口时会写入 warning，不再把缺口数误报成 0。
- **过期刷新**：`descriptionSha256` 与当前英文简介不一致，或介绍生成时间超过 `refreshAfterDays`（默认 90 天）时，自动补全会重新抓取 README 并重生成；也可手动执行 `python automation\run.py intros --refresh-stale --max-age-days 90 --json`（`--refresh` 为全量重建）。
- README 获取优先使用 GitHub API，可设置 `GITHUB_TOKEN` 提高限额；仓库没有 README 或已不可访问时只依据原始英文简介生成，并记录为没有可用 README。`verify` 会检查已收录工程的介绍覆盖率和格式。
- **优先使用 DSH 正在运行的 LLM**：Host 插件 [plugin/llm-bridge.js](plugin/llm-bridge.js) 启动一个只绑定 `127.0.0.1` 随机端口、带每进程随机 Bearer 令牌的 OpenAI 兼容桥（描述文件为不提交的 `.state/intro-llm-bridge.json`）。每次翻译请求都实时读取 DSH 的 `agentDefaultModel.currentSelection()` 并通过 `llm.stream` 调用当前选中的供应方/模型（例如 `workbuddy/deepseek-v4.1-flash`），自动关闭思考（不支持时退回模型默认）；因此**在 DSH 里切换模型后下一次翻译立即生效**。Python 先用带令牌的 `/v1/healthz` 探测桥是否存活；桥健康时既作为主通道，也作为两台机器自动补全的默认开关（介绍条目的 `model` 记录实际返回的 `供应方/模型`）。DSH 未运行或桥文件过期时忽略桥，继续用本地配置的独立通道/回退。插件卸载时会关闭桥并删除描述文件。
- **模型配额用尽时的本地回退**：`intro-config.json` 可加 `fallbacks` 数组；此外自动补全会探测 Ollama 的 `/api/tags`，只在服务可达且已安装 `qwen3.5:4b*` 时选精确标签并追加本地回退（优先 `qwen3.5:4b`，其次 `qwen3.5:4b-mlx-32k` 等；macOS 实测可用的是 `qwen3.5:4b-mlx-32k`，直接请求不存在的 `qwen3.5:4b` 会返回 404）。自动回退使用 `reasoning_effort: none`、`maxPromptChars: 2200`、`maxTokens: 320`、`timeoutSeconds: 300` 和 170 字压缩，设置 `autoLocalFallback: false` 可关闭探测。主通道返回配额用尽（如 `HTTP 429 AccountQuotaExceeded`/中文“额度不足”“积分不足”，会读取重置时间）或 `401/403` 时，把该通道指纹与暂停截止时间写入不提交的 `.state/intro-provider-state.json`，同一轮其余项目及后续触发都跳过它；普通限流 `AccountRateLimitExceeded` 仍按退避重试。任何主通道错误都会继续尝试后续回退，回退通道只认自己显式配置的 `apiKey`/`apiKeyEnv`；`extraBody` 合并进请求体。介绍记录的 `model` 写实际生成它的模型。

## 数据口径（先看这一节）

榜单只记录项目**上榜时**的 Star。系统不会把「最近一次观测」伪装成实时值。

| 概念 | 定义 |
|---|---|
| 今天 | 固定按 `Asia/Shanghai`（UTC+8）的日历日期；文件日期用 `YYYY-MM-DD` |
| 当天事实 | 从 `https://github.com/trending?since=daily` 直接抓取并解析；当天**只**用这个来源。实际页面返回多少条就保存多少条，不为凑条数伪造数据 |
| 历史事实 | 对**严格早于今天**且本地缺失的日期，从上游归档的 `.data/snapshots/YYYY-MM-DD.json` 取当前最终版本 |
| 不可变 | 每个日期只写一次 `data/daily/YYYY-MM-DD.json`，已存在绝不覆盖；上游以后怎么改都不改已冻结文件 |
| 事实来源 | 只有日文件是事实。全部派生文件都由脚本从全部日数据全量重算，不手工编辑 |
| 项目唯一键 | `owner/name` 统一小写。只在聚合层去重，**每日原始榜单完整保留**。上游没有 GitHub 数字 ID，改名会被视为新项目，这是数据源限制 |
| `starsLatest` | 该项目**最近一次上榜时**观测到的 Star；同时保存 `starsLatestDate / lastSeen`。今天没上榜的项目保留上次观测值，**不是实时 Star** |
| `deltaSincePrevious` | 最近一次观测减去**该项目自己上一次上榜**时的观测。可能相隔多天，因此同时给出 `elapsedDays`、`avgDailyDelta`，不叫单日增长 |
| `deltaSinceFirst` | 最近一次观测减去该项目第一次被观测时的 Star |
| 单日新增 | `starsToday` 是来源页面给出的「今日新增 Star」。汇总到全部工程时只展示在榜项目，不把缺失项目的增长凭空补上 |
| 今日新增工程 | 今天上榜的项目中，在更早日期的任何记录里都没出现过的工程数量 |
| 今日再次上榜并更新 | 今天上榜、且之前出现过；更新原行的最新观测、上榜次数与增量。它不是新增一行 |
| 今日未上榜保持 | `trackedBefore - updatedProjects`：既有项目中今天没出现的，整行保持不变（包括 `lastSeen`、`starsLatest`） |
| 今日更新项目净增 | 今日所有再次上榜项目 `deltaSincePrevious` 之和。因每个项目对比的是各自上次观测，各期间可能不同，**不是单日整体净增** |
| 原始排位 | 上游归档的 `rank` 是分语言/来源的子榜编号，可能重复；本项目用 `order` 保存抓取时的来源展示顺序，聚合中的 `bestRank` 取最小的 `order`，不把它称作全站排名 |

首页的统计分为两套：**今日榜单口径**（今日上榜数、今日新增合计、当日总 Star、语言分布）与**全部工程去重口径**（累计独立项目、最近观测 Star 合计、今日新增/更新）。两者不会混在一起。

## 首次与后续增量：为什么每次都全量重算

用户要求的「第一次全量、第二次基于第一次看今天有无新增量并放入新表单」成立，但不能把上一版总表当作唯一增量基线：日后补上历史缺口时，会多出更早的观测，只做追加会让 `firstSeen`、`appearances`、`starsAtPrevious` 全部失真。因此实现为：

1. 原始事实 `data/daily/YYYY-MM-DD.json` 永远不可变、完整保留。
2. 任一触发只要日数据有变化，就从**全部日文件**重算当前总表，覆盖旧总表版本（Git 历史保留每次版本）；数据约 1,000 个项目，重算只需毫秒级。
3. 同时生成**增量变更表** `data/projects/changes/YYYY-MM-DD.json`：当天新出现的工程、再次上榜并更新的工程及增量。它是某覆盖日期相对上一可得日期的确定性增量，历史缺口回填后受影响日期的增量自动重算修正。
4. 老项目再上榜更新原行；新项目追加一行；今天缺席的项目不动。
5. 幂等判定是「覆盖日期 + 内容」而不是执行次数：同一天再次打开/唤醒/切回，远端已有当天数据时只快进拉取；本地日数据与派生表没变化就不生成提交，不重复计数。

```text
触发（启动 / 窗口重新激活 / 系统唤醒 / 网络恢复）
  → 去抖 + 单任务队列
  → git fetch origin main
  → 远端已有今天？ ── 是 → 快进本地，结束；不访问 GitHub Trending，不访问归档
  → 否：尝试原子认领 claims/YYYY-MM-DD（带设备标识、一次性 nonce、租约）
  → 认领成功：GitHub Trending 直采今天 → 校验 → 写不可变日文件
  → 归档补齐所有严格早于今天的缺口（已存在日期绝不覆盖）
  → 从全部日文件重算总表、项目序列、每日增量、manifest
  → 生成确定性页面视图 data/views/、静态项目/日期页、Feed 与导出
  → git commit data/ p/ d/ exports/ sitemap/feed/robots → git push origin main
        成功：清理自己的认领分支，删除租约
        然后在榜单已上线后，可选地补全/刷新中文介绍并追加独立提交（失败只记 warning）
        被抢先：fetch；远端已有今天 → 丢弃本机结果，reset 到远端版本
  → 无变化：不产生新版本
```

> 注：`changes.html` 现在只是指向 `day.html#changes` 的静态兼容跳转；每日详情与增量记录使用同一个日期档案页。

## 双机协作机制（macOS + Windows）

Git 仓库既是代码与网页，也是两台机器的唯一同步介质。两边都运行同一份 Python 标准库脚本，通过 DSH 插件触发；**不安装系统计划任务，不设每天几点**。

| 情况 | 行为 |
|---|---|
| 两台都打开 DSH | 各自先 fetch；Mac 先认领成功并直采推送，Windows 在等待轮询中看到远端已有当日文件，直接快进，不访问 GitHub Trending，也不重复提交 |
| Windows 后打开（Mac 已完成） | 第一次 fetch 已看到今日文件，直接快进，结束当天采集 |
| Windows 先完成 | 对称处理 |
| 认领者中途关掉 DSH / 进程被杀 | 租约默认 300 秒。其他机器在租约内尊重对方、返回 `waiting` 等下次触发；租约过期后以 `--force-with-lease=<旧提交>` 原子接管，只有一个接管成功 |
| 推送冲突 | 先重新 fetch；远端已有今天则本机 commit 丢弃并 `reset --hard origin/main`，采用对端；远端前进了其他数据则基于新基线重试一次 |
| 当天直采失败 | 释放认领（另一台可立即重试），已成功补齐的历史仍可发布；状态 `partial`，当天不伪造、不借用昨天或归档数据；下次触发再直采 |
| 历史归档暂不可用 | 保留缺口并记录 warning，不影响当天直采；下次有效触发再补 |
| 断网 / fetch 失败 | 状态 `error`，不写今日事实、不推送脏数据；下次触发重试 |
| 周六/连续多天没开 DSH | 下次打开时 `fetch` 后仍缺今天 → 认领、直采今天，再把没开期间所有严格早于今天的缺失日期从归档一次性补齐；若归档尚未发布某天则保留该缺口下次再试 |
| 本机已有同步在跑 | `.state/sync.lock` 跨进程锁 + 插件单任务队列；后到触发合并，不并行写文件 |

认领分支形如 `claims/YYYY-MM-DD`，它与 `main` 的更新相互独立；Git 首次创建同名分支的推送是原子的，先成功者获得当天采集权。认领提交只含元数据，不改工作树。

## DSH 插件（Host + Client）

工程内的 [plugin/](plugin/README.md) 是可直接安装的本地 bundle `@local/dsh-github-trending-daily`，Host 与 Client 在同一个包里：

- **Host**：插件激活后后台启动一次同步；每 30 秒比较墙钟与单调时钟，发现休眠恢复后的时间跳变（≥15 秒）触发；监听注销时清理定时器/子进程并移除触发通道。通过 `ctx.connection.rpc`（不可用时降级为需要认证的 `webServer` 路由）暴露 `trigger` / `status`，不监听端口、不创建会话；默认不调用模型，只有中文介绍补全启用时才在发布后调用当前 DSH 模型或兼容 OpenAI 的模型接口。
- **Client**：在 DSH 的 Web/Desktop 渲染进程中监听 `focus`、`visibilitychange`、`online`、`pageshow`，650 ms 去抖后调用认证的 `ctx.connection.rpc.call('/github-trending-daily','trigger',{reason})`；使用宿主自身连接，绝不硬编码 localhost 端口或读写其他插件 DOM。不注册任何可见 slot，不改 DSH 界面布局。
- **调度**：启动、系统唤醒可立即触发；窗口/可见性/网络触发共享 3 分钟冷却，且冷却只锚定最近一次**成功**运行——失败的运行不会压制 `network-online` 或切回窗口的恢复尝试。运行中到达的焦点/可见性/网络触发直接丢弃（不排队）；运行中的唤醒等非焦点触发合并为一个待执行任务。延迟的启动检查若发现已有一轮成功同步或正在运行，不会再排一次。
- 运行状态写入 `.state/plugin-status.json`（忽略提交），同步日志写 `.logs/automation.log`。插件只调用本仓库 `automation/run.py`，不读取任何令牌。

已在 macOS 本机 DSH `0.3.0-rc.3` 与 `0.4.0-rc.1` 的 `desktop` profile 中以本地目录方式安装。当前 `engines.dsh` 为 `^0.3.0-rc.3 || ^0.4.0-rc.1`；DSH 升级后若版本范围未覆盖运行时，插件管理器会以 `incompatible-version` 跳过整个 bundle。插件管理器要求本地插件目录保持在此工程位置；不要把 `plugin/` 单独复制到别处后还期待自动定位到本仓库（可用配置 `repoPath` 覆盖）。

### macOS 已部署步骤（可复现）

1. 确保 DSH、Git、Python 3.9+ 可用；本机有系统 `/usr/bin/python3` 即可，无第三方 pip 包。
2. 在 DSH 中安装本地插件目录 `plugin/`（本次由 DSH 的 plugin_manager 安装；手工方式是在 **Plugins → Add plugin** 选择该目录）。也可以在别的环境用 DSH 提供的插件管理入口安装同一路径。
3. 重新打开 DSH 或在插件列表确认已启用，观察 `.state/plugin-status.json` 出现 `lastRun`。首次激活会立即同步。
4. 不需要、也没有为本项目创建 `launchd` LaunchAgent 或 cron。

## Windows 部署

1. 安装 **Git for Windows**（含 Git Credential Manager）与 **Python 3.9+**（python.org 安装包，勾选加入 PATH；只用标准库）。
2. 在 PowerShell 配置 Git 能访问你的 GitHub 账号（与 `wowchen@126.com` 对应的 GitHub 账号是 `wowchen`，其公开提交使用该邮箱）。首次可让 Git Credential Manager 弹出浏览器登录；不要把手写 token 放进仓库。
3. 克隆并运行一键准备脚本：

```powershell
cd $HOME\Documents
git clone https://github.com/wowchen/20261216-github-trending-daily.git
cd .\20261216-github-trending-daily
powershell -ExecutionPolicy Bypass -File .\automation\setup_windows.ps1
```

   [setup_windows.ps1](automation/setup_windows.ps1) 会检查 Git/Python 版本、只为本 clone 设置缺失的 Git 身份与 LF 策略、`git fetch`、以前台方式跑一次相同同步入口（默认 `--trigger manual`）、运行 `verify` 校验数据，并输出需要手工在 DSH 中添加的插件绝对路径。它不写系统计划任务、不修改用户级 Git 配置、不保存凭据。首次认证由 Git Credential Manager 负责。
4. 打开 Windows 上的 DSH：**Plugins → Add plugin**，选择 `<仓库路径>\plugin` 这个本地目录，确认插件 `@local/dsh-github-trending-daily` 已启用。重启一次 DSH 后插件随 DSH 启动自动同步。
5. 若 Windows 的 DSH 启动环境找不到 Python，可在插件配置里设置 `python: C:\Path\To\python.exe`（见 [插件说明](plugin/README.md)）。无需安装 Node 依赖来运行同步或网站。

> **Windows 实测**：本工程已在 Windows + DSH `desktop` profile 上完成部署验证：本地插件 `@local/dsh-github-trending-daily` 已安装启用，启动同步成功，状态写入 `.state/plugin-status.json`；`python automation\run.py doctor --json` 与 `verify --json` 通过。Windows 上无需 WSL，也不需要 Node 依赖来运行同步或网站。部署后可用 `python automation\run.py status --json` 查看最近一次插件同步结果；Git 身份、凭据与路径以本机实际配置为准。

## 本地查看网站

网站使用相对路径与 `fetch` 加载数据，请用 HTTP 服务而非 `file://` 双击：

```bash
cd 20261216-github-trending-daily
python3 -m http.server 8080 --bind 127.0.0.1
# 打开 http://127.0.0.1:8080/
```

GitHub Pages 从 `main` 分支根目录直接发布，无需外部构建服务。Pages 部署的是仓库里已提交的 HTML/CSS/JS、页面视图 `data/views/`、静态 `p/`、`d/`、Feed 与导出文件；`sync` 在本地确定性地生成它们并随事实一起推送，所以 push 成功后 Pages 构建完成即线上更新。首页首次打开读取 `data/views/home.json`，日期档案读取对应 `data/views/day/*.json`，项目档案只读取 `data/views/repo/*.json`；不再由浏览器加载整库。

## 命令行

所有入口是 [automation/run.py](automation/run.py)，Python 3.9+，只依赖标准库（`intros` 调用外部模型 HTTP 接口时也只使用标准库）。

```bash
python3 automation/run.py sync --trigger manual --json   # 双机同步主流程（插件也调用它）
python3 automation/run.py aggregate --json               # 从全部日数据重建派生表 + 页面视图 + 静态页/Feed/导出（不联网、不提交）
python3 automation/run.py verify --json                  # 严格验证：日文件、派生表、视图、静态页/导出、中文介绍覆盖率与格式
python3 automation/run.py intros --json                  # 结合 README 补全缺失中文介绍（需模型密钥）
python3 automation/run.py intros --refresh-stale --max-age-days 90 --json  # 仅刷新描述变化或超龄介绍
python3 automation/run.py status --json                  # 数据与插件最近状态
python3 automation/run.py doctor --json                  # 环境体检（含中文介绍覆盖）
```

`sync` 的 `--trigger` 只用于日志/溯源（如 `startup`、`system-wake`、`window-active`、`manual`），不会创建调度器。离线聚合不需要网络。`verify` 期望从最早到最近日期连续；若归档某天确实缺失，会明确报告缺失日期，不会偷偷补假数据。当前真实数据校验：276 个日文件、1,025 个去重工程、6,887 条观测、279 个派生文件、1,349 个页面视图、1,309 个静态页面/导出文件全部与重算逐字节一致。

## 数据与目录

```text
20261216-github-trending-daily/
├── index.html / day.html / repo.html  # changes.html 是兼容跳转别名
├── assets/
│   ├── styles.css          # 手写响应式亮/暗主题设计系统
│   ├── app.js              # 拉取 JSON、筛选排序、SVG 环形图/柱状图/折线图
│   └── favicon.svg
├── data/
│   ├── daily/YYYY-MM-DD.json          # 不可变事实：每天一份
│   ├── projects/
│   │   ├── latest.json                # 当前去重总表：一个工程一行
│   │   ├── intros.json                # 白话中文介绍登记表（含 README 来源指纹）
│   │   ├── series.json                # 每个工程按日期升序的观测序列
│   │   └── changes/YYYY-MM-DD.json    # 各日确定性增量
│   ├── manifest.json                  # 日期索引、站点统计、近30日趋势数据（内部聚合表）
│   └── views/                         # 浏览器按页取的紧凑视图（home、projects、day、repo）
├── p/{owner}/{name}/index.html        # 静态预渲染项目页（1,025 个）
├── d/YYYY-MM-DD/index.html            # 静态预渲染日期档案页（276 个）
├── exports/                           # projects.csv / projects.ndjson / observations.ndjson
├── feed.xml / feed.json / sitemap.xml / robots.txt
├── automation/
│   ├── run.py
│   ├── config.json         # 时区、直采地址、归档地址、认领租约、轮询参数
│   ├── trending_daily/     # models / direct / archive / aggregate / gitrepo / sync / intros / views / sitegen / publish
│   ├── tests/              # 55 个 Python 单元+集成测试（含视图/静态页/介绍刷新）
│   └── setup_windows.ps1
├── plugin/                 # DSH Host + Client 本地插件，含 Node coordinator 测试
├── .gitattributes          # LF；Windows 脚本用 CRLF
├── .gitignore              # .cache .state .logs __pycache__ 不入库
├── LICENSE                 # MIT（代码）
└── README.md
```

单个日文件同时记录顶层的 `source / fetchedAt / archivedAt / collectedBy / selection / provenance / contentHash`。直采文件注明 URL 与触发来源；归档文件注明上游提交 SHA 与具体路径。`.cache/`、`.state/`、`.logs/` 是本机运行缓存与状态，绝不提交（`.state/intro-config.json` 仅是可选的本地覆盖/显式关闭文件，可能含本机模型密钥，只留在本机；DSH 模型桥健康时自动补全默认开启）。

### 原始事实示例

[data/daily/](data/daily) 中每份文件结构相同，记录当天完整榜单。仓库里的真实文件是唯一示例；`repos[]` 的规范化字段为 `key, owner, name, url, description, language, stars, forks, starsToday, rank, order, fetchedAt, source`。`contentHash` 是对观测内容的 SHA-256，聚合表的 `sourceFingerprint` 汇总了全部日文件的顺序与哈希。

## 验证与测试

```bash
# Python 单元 + 本地临时 Git 远端集成测试（不会碰真实 GitHub）
python3 -m unittest discover -s automation/tests -t . -v
# Windows 若终端不是 UTF-8，可先设置 $env:PYTHONUTF8="1"（测试输出中文更稳定）

# 插件单任务/合并/冷却/异常/注销 + Client 监听模拟测试（Node 22+）
node --test plugin/test/*.test.mjs

# 真实数据一致性
python3 automation/run.py verify --json
```

Python 测试覆盖：

- GitHub Trending 实际 HTML 形状解析、K/M/千分位、缺星数/空页/重复行拒绝、规范化与哈希防篡改。
- 归档本地裸仓克隆、最终快照读取、刷新后取到新日期。
- 去重、老项目更新原行、新项目追加、缺席保持、跨多天对比、首次/上次增量、日均、增量表逐日摘要。
- 事后补历史中间缺口导致的全量重算：`firstSeen`、`appearances`、`starsAtPrevious`、后续日期的变化自动修正且无重复项目。
- 幂等写派生文件与清理过期增量文件。
- 临时真实 Git 远端上的双机场景：首次全量、同日再次触发不重复请求且 HEAD 不变、第二台机器直接拉取且零直采、线程模拟两台同时（一台等待另一台发布后拉取）、活跃认领被尊重、过期认领原子接管、推送冲突远端优先、直采失败释放认领后重试、跨天更新与缺席保持、后来补历史缺口重算。
- 中文介绍：README 清洗（徽章/图片/HTML/代码块）、提示词同时包含英文原简介与 README、输出规范化、登记表校验与覆盖率、单个项目失败隔离、已存在条目跳过、本地自动补全开关、描述变化/超龄的过期刷新（`refreshAfterDays` 默认 90 天）；三个主页面默认深色且仍可记住浅色选择，`changes.html` 是无索引兼容跳转。
- 页面视图与静态化：确定性视图内容（首页只含当日/趋势、日视图只含当日介绍、项目视图只含自身轨迹）、项目分页、视图幂等写入与旧文件清理、静态项目/日期页无 JS 可读、相对链接、RSS/JSON Feed、Sitemap、CSV/NDJSON 导出、静态页清理，以及真实数据载荷预算（首屏视图、单日视图、项目分片中位数上限）。

Node 测试共 24 项：Host 调度器的单任务/合并/焦点冷却/失败后恢复不被冷却封锁/启动延迟竞态只跑一次/异常隔离/注销，Host 通道注册（原生 `connection.rpc` 优先、被拒时降级到 WebServer 路由、无效请求拒绝、处理器异常隔离、无载体明确报错），DSH 活动模型桥（消息与系统提示转换、实时读取当前 `provider/model`、`reasoningEffort=off` 优先及不支持时重试、令牌鉴权、描述文件生命周期），以及 Client 监听器在模拟 DSH 上下文中的 focus / visibilitychange / online / pageshow 映射、650 ms 去抖、RPC 失败容错和资源清理。“已安装并启动同步”的直接证据来自 DSH 插件列表、插件运行状态与 `.state/plugin-status.json`；“窗口切回后实际触发”的验证来自等价上下文测试，而非对真实 DSH 窗口的强制操作。

## 排错

| 现象 | 排查 |
|---|---|
| 页面一直加载/提示失败 | 是否用 `file://` 打开？改用本地 HTTP 服务或 GitHub Pages；查看浏览器控制台网络错误 |
| 今天状态 `waiting` | 另一台设备正在采集（`via` 带对方标识）；等对方推送后下次焦点/唤醒自动拉取。若对方中途崩溃，租约默认 300 秒后下次触发接管 |
| `direct` 错误 | 打开 GitHub Trending 页面是否可访问、HTML 结构是否改版；脚本只在解析到有效仓库行且字段合法时写文件，不会写空/半截数据 |
| `partial` | 直采失败但历史已发布。检查 `.logs/automation.log`，恢复网络后再次打开 DSH 或手动 `sync` |
| 推送被拒/认证失败 | 在本机终端确认 `git -C 仓库路径 push --dry-run origin main` 或 `git fetch` 凭据可用；Windows 重新登录 Git Credential Manager；macOS 使用钥匙串 |
| `git fetch`/`push` 超时、连接被重置 | Git for Windows 默认不读取系统代理。若本机需要代理才能访问 GitHub，可只为本仓库设置：`git config --local http.proxy http://127.0.0.1:<你的代理端口>`；本次 Windows 部署已按实际代理配置。用 `git config --local --get http.proxy` 查看 |
| 页面数字没立刻变 | 检查 `.state/plugin-status.json` 的 `lastRun`；GitHub Pages 部署通常几十秒到数分钟；本地强刷或直接看 `data/views/home.json` / `data/manifest.json` 的日期；若 `verify` 提示视图不一致，运行 `python automation\run.py aggregate --json` 重建 |
| 插件没加载 / 热榜一整天没更新 | 先看 DSH 插件列表里是否有 `@local/dsh-github-trending-daily`。若缺失且 bundle 列表报 `error.code: "incompatible-version"`，说明 `engines.dsh` 未覆盖升级后的 DSH；拉取覆盖当前运行时的最新 `plugin/` 并重新加载。若存在但 `fiberPhase: "failed"` 且诊断是 `connection: RPC channels require a WebServer`，说明还是旧版 `connection.rpc.handle()` 注册方式，需含 `plugin/rpc.js` 的 WebServer 降级通道。重新加载后确认 `fiberPhase: "active"`、`.state/plugin-status.json` 的 `lastRun` 已更新。另确认安装的是当前仓库 `plugin/` 本地目录；Windows 上 Git 代理、Python 路径问题见上两行 |
| 项目只显示英文简介 | 运行 `python automation\run.py verify --json` 查看缺失工程；DSH 模型桥健康时自动补全默认开启。检查 `.state/plugin-status.json` 的 `intros` 与 `.logs/automation.log` 的 warning；若本机 `.state/intro-config.json` 写了 `enabled: false` 请删除或改为 true。独立 CLI 仍可用 `INTRO_API_KEY` 执行 `python automation\run.py intros --json` |
| 中文介绍自动补全失败 | 模型接口、额度或密钥错误会记 warning，不影响榜单；主通道失败会依次尝试显式 fallbacks 和自动发现的本地 Ollama。确认 `.logs/automation.log` 的失败项目与 provider 错误，运行 `ollama list` 核对精确模型标签（macOS 常为 `qwen3.5:4b-mlx-32k`，不是 `qwen3.5:4b`）；`.state/intro-provider-state.json` 记录被暂停的额度/鉴权通道 |
| 打开不是深色 / 切换后没保存 | 新访客默认深色；检查浏览器是否禁用了 localStorage，或在控制台查看 `document.documentElement.dataset.theme`。要恢复默认深色，可清除键 `trending-daily-theme` 的本地存储 |

## 技术架构图

[静态技术架构图](docs/architecture/architecture.html)（[SVG](docs/architecture/architecture.svg) / [PNG](docs/architecture/architecture.png)）把 DSH 触发、Git 双机认领、不可变日事实、确定性重建、按页分片交付与可选中文介绍串成一张图。候选先由 Archify v3.3.5 带源码证据生成并通过 showcase 校验，再由 Diagram Design 精修为无脚本、离线可读的静态图版；读图说明、源码证据与保真取舍见 [docs/architecture/README.md](docs/architecture/README.md)。

## 许可与归属

本项目代码以 [MIT License](LICENSE) 发布。历史归档数据来自 [furkankoykiran/awesome-trending-repos](https://github.com/furkankoykiran/awesome-trending-repos)（MIT），GitHub Trending 数据归各项目与 GitHub 所有。站点不是 GitHub 官方产品，仅供观察与研究。
