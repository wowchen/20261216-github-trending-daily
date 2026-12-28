# 热榜日报 · 技术架构图

> 最终静态图：[architecture.html](architecture.html)（自包含 HTML） · [architecture.svg](architecture.svg)（矢量） · [architecture.png](architecture.png)（2× PNG，2880×2960）

这张图回答两个问题：**什么时候同步**，以及**一条榜单如何变成可发布的静态站点**。图以工程当前 `HEAD` `34990d9d1d5ec9383a992b0e15162aa2cb112fba` 的源码为依据，先由 Archify 生成带源码证据的候选图并通过 showcase 门禁，再由 Diagram Design 重绘为无脚本的静态图版。

## 读图顺序

1. **触发与协作（01）**
   - DSH Client 监听 `focus`、`visibilitychange`、`online`、`pageshow`，去抖 650 ms 后经宿主认证的 `ctx.connection.rpc.call('/github-trending-daily', 'trigger', {reason})` 通知 Host，不硬编码端口。
   - Host 的 `SyncCoordinator` 负责单飞、合并与以**最近一次成功**为锚的 180 s 冷却；启动延迟 900 ms，唤醒检测每 30 s 比较墙钟与单调时钟，漂移 ≥15 s 触发 `system-wake`。它只负责调度并 `spawn` 仓库里的 `automation/run.py sync`，不直接抓数据。
   - 所有设备只通过 `GitHub origin/main` 与 `claims/YYYY-MM-DD` 分支协作；没有计划任务或中心服务器。

2. **采集、事实与确定性重建（02）**
   - `sync_repository()` 先加 `.state/sync.lock` 跨进程锁并 `fetch origin/main`。远端已有今天则快进并停止，不访问 GitHub Trending 或归档。
   - 否则以带设备标识、一次性 nonce、300 s 租约的元数据提交原子推送 `claims/YYYY-MM-DD`。被活跃认领挡住时轮询 `main`（间隔 3 s、最多 45 s）；租约过期用 `--force-with-lease` 接管。赢家才直采，`finally` 清理认领；推送冲突时远端优先，其他数据前进则基于新基线重试一次。
   - 今天只从 `https://github.com/trending?since=daily` 直采：`urllib.request` 抓 HTML，正则解析 `Box-row`，`parse_count` 处理千分位与 K/M，`normalize_repo` 规范成稳定字段；构造带 `contentHash`、来源与触发溯源的日文档，用 `write_json_exclusive` 写入 `data/daily/YYYY-MM-DD.json`。已有日期绝不覆盖。
   - 严格早于今天的缺口从 `awesome-trending-repos` 浅克隆镜像的 `.data/snapshots` 回填；归档单日失败只记 warning，保留缺口下次重试。
   - `compute_derived()` 从**全部日文件**重算：按小写 `owner/name` 去重，第一遍生成 `latest.json` 与 `series.json`（`starsLatest` 是最近一次上榜观测，不是实时 Star；`deltaSincePrevious` 对比项目自己上一次上榜，并带 `elapsedDays` / `avgDailyDelta`）；第二遍生成逐日 `changes/*.json`（新增、再次上榜并更新、缺席保持、净增）与 `manifest.json`（`sourceFingerprint` 汇总日期顺序和日内容哈希）。
   - `build_public_artifacts()` 再把派生表、日文件与中文介绍登记表变成：按页视图分片 `data/views/`、预渲染的 `p/<owner>/<name>/` 与 `d/YYYY-MM-DD/`、RSS / JSON Feed、sitemap、robots、兼容跳转页与 CSV / NDJSON 导出。它不调用模型、不联网，只写变更文件并清理过期产物。
   - `sync` 只提交公开路径（`data/ p/ d/ exports/ sitemap feed robots changes`）并推送 `origin main`；无变化不产生提交。发布成功后再进入可选分支。

3. **托管与读取（03）**
   - GitHub Pages 直接从 `main` 根目录发布，没有独立前端构建。
   - 浏览器端是原生 HTML / CSS / JS，默认深色并可记住浅色选择。首页只请求 `data/views/home.json`；工程图谱滚动到视口才取 `projects/page-001.json` + `projects-index.json`；搜索、排序、加载更多才取 `projects-text.json`；日期档案取 `day/<date>.json` 或 `latest.json`，项目档案只取 `repo/<owner>__<name>.json`。
   - 静态 `p/`、`d/` 页面不需要 `app.js`，无 JS 也可读，并带 JSON-LD、轨迹 SVG 与相对链接。

4. **可选分支：发布后中文介绍**
   - DSH 模型桥健康时默认自动开启（显式设置本机忽略提交的 `.state/intro-config.json` 为 `enabled: false` 可关闭）；没有桥的独立 CLI 仍要求该文件启用。`_publish_intro_enrichment` 在榜单已提交并推送（或拉到对端结果）之后调用 `auto_fill_intros`，默认每轮最多 20 条、2 并发，只补缺失、简介哈希变化或超过 `refreshAfterDays`（默认 90 天）的条目；主通道失败时尝试配置的回退和自动探测到的本地 Ollama。
   - README 优先走 GitHub API（可配 `GITHUB_TOKEN`）并有 raw 回退；清洗徽章、图片、HTML、代码块后截到 5200 字符，与原英文简介一起送入兼容 OpenAI Chat Completions 的接口；输出规范化并校验 12–800 字符，登记 `zh`、模型、时间、`descriptionSha256` 与 README 路径 / URL / SHA-256。
   - 结果写 `data/projects/intros.json`，再刷新页面视图与静态产物并作为独立提交推送；失败或冲突只记 warning、回滚本次介绍文件，不阻塞榜单，页面回退英文原简介。

5. **确定性闸门**
   - `verify` 从日文件全量重算派生表、页面视图与静态产物并逐字节比对，同时检查日文件 schema / 哈希 / 日期连续性、介绍格式与覆盖率。
   - 测试覆盖真实 HTML 形状解析、去重与增量、全量重算修正历史缺口、临时真实 Git 远端的双机竞态、视图载荷预算、插件单飞 / 合并 / 冷却 / 异常与 Client 监听模拟。

## 源码证据

| 图中节点 / 关系 | 源码 |
|---|---|
| Client 事件、650 ms 去抖、RPC | [plugin/client.js](../../plugin/client.js) 7–67 |
| Host RPC、启动 / 唤醒、spawn Python | [plugin/index.js](../../plugin/index.js) 234–287 |
| 单飞、合并、成功冷却 | [plugin/coordinator.js](../../plugin/coordinator.js) 27–101 |
| 同步主流程、锁、认领、重试 | [sync.py](../../automation/trending_daily/sync.py) 406–497, 500–680, 683–760 |
| 远端 fetch / commit / push 与认领分支 | [gitrepo.py](../../automation/trending_daily/gitrepo.py) 77–122, 141–174 |
| Trending 抓取、HTML 解析、数量换算 | [direct.py](../../automation/trending_daily/direct.py) 35–159 |
| 历史浅镜像与最终快照读取 | [archive.py](../../automation/trending_daily/archive.py) 46–87, 115–155 |
| 日文档规范化、SHA-256、严格校验 | [models.py](../../automation/trending_daily/models.py) 22–130, 133–202 |
| 全量重算 latest / series / changes / manifest | [aggregate.py](../../automation/trending_daily/aggregate.py) 58–326 |
| 视图分片、静态页、Feed、导出 | [views.py](../../automation/trending_daily/views.py) 51–243；[sitegen.py](../../automation/trending_daily/sitegen.py) 563–747；[publish.py](../../automation/trending_daily/publish.py) 12–33 |
| 浏览器按页加载、滚动懒加载、全文按需 | [assets/app.js](../../assets/app.js) 511–553, 597–650, 752–757, 992–1005 |
| 介绍生成、清洗、重试、登记、自动补全 | [intros.py](../../automation/trending_daily/intros.py) 124–214, 245–315, 351–512, 626–681 |
| 逐字节重算校验与入口命令 | [automation/run.py](../../automation/run.py) 94–232, 399–437 |
| Pages 根目录发布、载荷实测 | [README.md](../../README.md) 25–47, 177–187 |

Archify 候选中的每个节点都带已校验的 `sources` 引用（27 个范围，绑定到上述 commit），完整证据链见 [candidate.json](../../.archify/architecture-trending-daily-20261217-134923/candidate.json)。

## 生成与校验记录

### 1. Archify：带源码证据的候选

- 版本：`tt-a1i/archify v3.3.5`，`--quality showcase --repo-root .`
- 候选：[candidate.json](../../.archify/architecture-trending-daily-20261217-134923/candidate.json)
- 交互式生成物：[trending-daily.archify.html](../../.archify/architecture-trending-daily-20261217-134923/trending-daily.archify.html)
- 交付回执：[trending-daily.archify.finalize-summary.json](../../.archify/architecture-trending-daily-20261217-134923/trending-daily.archify.finalize-summary.json)
- 结果：`ok: true`、`status: pass`；`validate / deliver / check / browser-check` 全过；`repositoryReferences` 为 `verified`（27 个引用）。

### 2. Diagram Design：静态精修

- 图型：Architecture · faithful；`viewBox 0 0 1440 1480`；15 个节点、15 条关系、4 个分区。
- 视觉：从工程 `assets/styles.css` 的浅色变量提取暖纸 `#f5f1e8`、墨绿 `#18251f`、珊瑚 `#b3381b` 与链接蓝 `#3267c8`；珊瑚只用于 `sync_repository()` 与“不可变日事实”两个核心写入点。
- 字体：全部系统字体栈，无外部字体、无 CDN、无脚本；`self_check.py --offline` 通过。
- 几何：`verify_geometry.py` 返回 `0 finding(s)`，标签遮罩、端口、正交走线均通过自动检查；已按 1× 预览和 2× 成品目视检查。
- 响应式：1600 px 桌面视口无横向溢出；390 px 视口仅局部 `.diagram-container` 横向滚动（`clientWidth 358 / scrollWidth 1440`），整页无溢出。
- 构建脚本：[build_architecture.py](build_architecture.py)（改图后重新生成 HTML，再导出 SVG / PNG）。

**保真取舍（fidelity ledger）**：核心调用链、数据流与失败语义均保留；`verify` 子检查、状态文件 / 日志、重试退避细节与逐项测试放在图下注记，不单独占节点；`p/`、`d/`、Feed、导出合并为“发布产物与视图分片”。可选分支画在“发布产物”之后，是**发布后钩子的逻辑触发**，实际调用点是 `sync.py` 的 `_publish_intro_enrichment`（Archify 候选中直接画为 `sync_repository → intros.py`）。

### 3. 重新生成

```powershell
python docs/architecture/build_architecture.py
python "$env:USERPROFILE\.agents\skills\diagram-design\scripts\self_check.py" --offline docs/architecture/architecture.html
python "$env:USERPROFILE\.agents\skills\diagram-design\scripts\verify_geometry.py" docs/architecture/architecture.html
python "$env:USERPROFILE\.agents\skills\diagram-design\scripts\export_svg.py" docs/architecture/architecture.html docs/architecture/architecture.svg --system-fonts
python "$env:USERPROFILE\.agents\skills\diagram-design\scripts\export_png.py" docs/architecture/architecture.html docs/architecture/architecture.png 2
```
