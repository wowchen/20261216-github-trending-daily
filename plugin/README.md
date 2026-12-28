# GitHub 每日热榜自动同步

这是 `20261216-github-trending-daily` 工程自带的本地 DSH 插件（Host + Client）。它把工程里的双机同步脚本接到 DSH 的生命周期上：**不创建定时任务、不新建会话**；DSH 模型桥健康时默认自动补全中文介绍（两台机器同一套规则），本机 `.state/intro-config.json` 只用于显式关闭（`enabled: false`）或覆盖参数；没有桥的独立 CLI 才需要该文件显式启用。补全发生在榜单数据推送之后，失败不影响榜单。

## English summary

`@local/dsh-github-trending-daily` connects the repository's cross-machine sync script to DSH lifecycle events. On DSH startup, system wake, or window reactivation it asks the Host to check the shared Git repository in the background. If today's snapshot is already published by another machine, it only pulls it. Otherwise one machine claims the day, collects GitHub Trending, backfills historical gaps, recomputes deduplicated project statistics, and publishes. Status is in `<repo>/.state/plugin-status.json` and detailed logs are in `<repo>/.logs/automation.log`. No chat is started and the plugin stores no token. While the Host model bridge is healthy, missing or stale Chinese intros are enriched automatically through the model currently selected in DSH (two workers, at most 20 per run), with local Ollama as a discovered fallback; a local ignored `.state/intro-config.json` is only needed to opt out (`enabled: false`), override settings, or configure a standalone CLI. Enrichment runs only after the snapshot has been pushed and never blocks the snapshot sync. This README's detailed configuration notes below are in Chinese.

## 触发时机

| 触发 | 实现位置 | 说明 |
|---|---|---|
| 打开 DSH / 插件激活 | Host `setTimeout` | 启动约 0.9 秒后预约一次初始检查；若期间窗口/网络触发已经启动或成功完成同步，本次启动不重复执行 |
| 系统睡眠后唤醒 | Host 周期检测 | 比较墙钟与 `process.hrtime` 单调时钟；墙钟多走 15 秒以上视为休眠恢复。客户端恢复可见时再兜一层 |
| DSH 窗口重新激活 | Client 监听 `focus` / `visibilitychange` | 经 DSH 已认证的 `ctx.connection.rpc` 通知 Host；使用宿主端口，不硬编码 localhost |
| 网络恢复 | Client 监听 `online` | 同样进入单任务队列 |

所有触发进入同一个 `SyncCoordinator`：同一时刻只跑一个后台子进程。焦点/可见性/网络触发在运行中会被直接丢弃（不排队），且共享 **3 分钟冷却**；冷却只锚定最近一次**成功**运行的完成时间，失败的运行不会封锁 network-online / 切回窗口等恢复触发。启动、系统唤醒可以立即触发；系统唤醒或手动触发在运行期间到达时合并为一个待执行原因。插件卸载或 DSH 退出时清理定时器、移除监听、终止子进程并移除 RPC。

## 后台做什么

Host 启动 `automation/run.py sync --trigger <reason> --json`，以 `.state/plugin-status.json` 写入每次运行的触发原因、退出码、耗时、结果状态与最近成功记录。脚本按「先看远端 main 有没有今天的数据」执行双机协作：已有就快进拉取、不访问 GitHub；没有就通过 Git 认领分支竞争当天采集权，从 GitHub Trending 直采当天、补齐历史缺口、从全部日数据重算统计并推送。无论只拉取、等待对端、发布、部分成功还是失败，运行摘要都会更新在状态文件中，详细分支记录追加到 `.logs/automation.log`。同步会先生成并提交页面视图 `data/views/`、静态项目/日期页、Feed 与导出，把当日榜单推送上线；之后为缺失、描述已变化或超龄（`refreshAfterDays` 默认 90 天）的项目补全中文介绍并追加独立提交。DSH 模型桥健康时自动补全默认开启（每次默认最多 20 条、2 并发），主通道失败依次尝试本地配置的回退和自动探测的 Ollama 精确模型标签；未启用或失败时摘要的 `intros` 字段与 warnings 会说明缺口数、原因或错误，且不阻塞榜单。完整口径见工程根目录的 README。

## 配置（可选）

默认自动定位插件所在仓库根目录和 Python，通常无需修改。需要覆盖时，在 `cordis.patch.yml` 中给 `github-trending-daily` 行加 `config`：

```yaml
- id: github-trending-daily
  config:
    repoPath: /absolute/or/relative/path/to/repo
    python: /usr/bin/python3
    focusCooldownMs: 180000
    wakeCheckIntervalMs: 30000
    wakeDriftThresholdMs: 15000
    startupDelayMs: 900
    runTimeoutMs: 900000
```

## 本地验证

- 查看状态：`<repo>/.state/plugin-status.json` 是每次插件运行的最新权威摘要（关注 `lastRun.result.status` 与 `lastSuccess`），也可通过插件 RPC `status`。
- 查看同步日志：`<repo>/.logs/automation.log` 记录每次后台运行的分支过程；若某次只拉取尚未来得及写日志，以状态文件为准。若 Client 到 Host 的 RPC 暂时不可用，浏览器开发者工具的 debug 级别可能显示 `host trigger unavailable`，插件不会因此报错或弹窗。
- 手动执行同一入口：`python3 automation/run.py sync --trigger manual --json`。
- 测试：`python3 -m unittest discover -s automation/tests -t .` 与 `node --test plugin/test/*.test.mjs`。

依赖：DSH `0.3.0-rc.3` 或 `0.4.x`（已在 `0.3.0-rc.4` 与 `0.4.0-rc.1` 实测）的 `connection.rpc`、`webServer` 与 Client 模块加载器；系统 Git、Python 3.9+（只用标准库）；首次运行需本机已配置可推送的 Git 凭据。插件不读取、不保存任何令牌。`engines.dsh` 必须覆盖当前 DSH 版本；DSH `0.4.0-rc.1` 会以 `incompatible-version` 直接跳过只声明 `^0.3.0-rc.3` 的整个 bundle，此时插件不会出现在活跃插件列表，也不会触发任何同步。

**Host 通道注册与降级（`plugin/rpc.js`）**：Host 声明 `inject: ['connection', 'webServer']`。在 `0.3.0-rc.3` 上通过 `connection.rpc.handle()` 注册 Client 触发频道 `/github-trending-daily`；`0.3.0-rc.4` 起从 Host 插件调用 `connection.rpc.handle()` 会抛出 `connection: RPC channels require a WebServer`（Connection 服务的自身上下文看不到 WebServer），该异常在旧代码里会让整个插件 fiber 变成 `failed`，启动/唤醒同步与中文介绍补全一起停摆。现在按顺序尝试：

1. `connection.rpc.handle()` 成功 → 使用 DSH 原生通道（`mode: connection-rpc`）。
2. 被拒绝 → 直接在 `webServer` 上注册同一路径、同一 JSON 信封、`auth: 'required'` 的前缀路由（`mode: webserver-routes`），Client 端代码无需改动。
3. 两条通道都不可用 → 只记 warning，不抛出；启动与系统唤醒仍通过 Host 自身的 `SyncCoordinator` 正常同步。

`fiberPhase` 应为 `active`；若为 `failed`，先看 DSH 插件诊断里的 `connection: RPC channels require a WebServer` 是否再次出现。

**用当前 DSH 模型翻译中文介绍（`plugin/llm-bridge.js`）**：插件激活后在本机 `127.0.0.1` 的随机端口启动 OpenAI 兼容桥并把 `{baseUrl, apiKey, provider, model, pid}` 写入不提交的 `.state/intro-llm-bridge.json`。`POST /v1/chat/completions`（需 `Authorization: Bearer <每进程随机令牌>`）每次请求都实时读取 `agentDefaultModel.currentSelection()`，再经 DSH `llm` 服务的 `stream()` 调用用户当前选中的模型；优先带 `reasoningEffort: "off"` 关闭思考，模型不支持时自动退回默认思考设置。Python 的 `auto_intro_settings` 探测到存活的桥后会自动启用补全并把它作为主通道，所以两台机器都不再依赖各自的开关文件，切换 DSH 模型后下一次补全立即跟随。桥不可用或调用失败时，先尝试本地配置的 `fallbacks`，并自动探测 Ollama `/api/tags` 中实际安装的 `qwen3.5:4b*` 标签（macOS 是 `qwen3.5:4b-mlx-32k`，不是旧文档名 `qwen3.5:4b`）追加本地回退；显式 `enabled: false` 可关闭自动补全。插件卸载时关闭 HTTP 监听并删除属于本进程的描述文件（只删除令牌匹配的文件，避免重载竞态误删新实例的桥）。
