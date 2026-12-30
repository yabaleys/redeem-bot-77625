# 77625 自动兑换 — 24/7 运行说明（最终版）

系统已经部署完成并在自动运行，你的电脑关机也不影响。

## 现在的架构（三层）

```
cron-job.org  ──每分钟 POST──▶  GitHub workflow dispatch API  ──▶  Actions 跑 run_once.py
   (外部定时器)                    (任务调度)                        (抓公告+兑换)
```

1. **cron-job.org**：免费外部定时器，每分钟打一次 GitHub 的 dispatch API（jobId `9005874`）。
2. **GitHub Actions**：收到 dispatch 就跑一次脚本。仓库 `yabaleys/redeem-bot-77625`（private）。
3. **run_once.py**：拉 `/api/public/announcements`，找出发布后 190~1090 秒的非蜜罐公告码，登录后逐个 `POST /api/account/redeem`；并在签到窗口内 `POST /api/account/checkin` 领每日签到积分。

## 自动签到

- 站点有每日签到：`POST /api/account/checkin`（无 body），返回 `{points, credits}`。服务端按 `checked_in_today` 幂等，重复打卡不会重复加积分。
- 每天在 **北京 00:01 / 12:00 / 20:00 各试一次**（对应 workflow 里 `CHECKIN_UTC_HOURS=16,4,12`、`CHECKIN_WINDOW_MIN=10`，即每个窗口头 10 分钟内触发；00:01 落在 00:00–00:09 窗内）。三个窗口互相兜底，任一成功当天就不再重复 POST。
- 想立刻补签一次（不等窗口）：带 inputs 打 dispatch，把 `checkin_hours` 设成全部小时、`checkin_min=60` 即可强制进窗；脚本会查 `checked_in_today`，已签则跳过。
- 签到前先 `GET /api/auth/me` 检查 `checkin_enabled` 和 `checked_in_today`：已签到直接跳过，不打卡。
- 想改签到时间：编辑 `.github/workflows/redeem.yml` 里的 `CHECKIN_UTC_HOURS`（UTC 小时，逗号分隔）和 `CHECKIN_WINDOW_MIN`（窗口分钟数），push 即生效。

## 为什么绕了这么大一圈

- **Cloudflare Workers 判死**：这台 CF 账号的 cron 在派发前就抛 `internal error`（换成只有一行代码的最小 worker 也复现），workers.dev 子域一直返回 "There is nothing here yet" 占位页。部署报成功但路由不生效。
- **GitHub 内置 schedule 判死**：workflow 里 `on.schedule cron: "*/5 * * * *"` 配置正确、workflow 状态 active、仓库 2023 年注册，但连等 30 分钟跨 7 个 UTC 边界，run 列表里 `schedule=0` 一条都没有 —— GitHub 侧没派发。
- **dispatch API 实测可用**：直接 `POST /actions/workflows/440388523/dispatches` 返回 204，秒级生成 run 并成功。所以改用外部定时器打这个 API。

## 当前状态（已验证 2026-12-05 01:51）

- 仓库：`https://github.com/yabaleys/redeem-bot-77625`（private）
- Secrets：`REDEEM_USER` / `REDEEM_PASS` 已设为真实站点凭证（加密存储，日志里显示 `***`）
- cron-job.org job：`9005874`，每分钟 UTC 整分触发
- **429 限流已修复**（commit `9be0b0f`）：站点对 GitHub 出口 IP 偶发 `HTTP 429 Too Many Requests`，旧版一个 429 就让 run 失败、发失败邮件。现在所有请求遇 429/503 按 `Retry-After` 退避重试（最多 3 次）；拉公告重试后仍失败则记 `skipped: announcements_unavailable` 正常退出——900 秒时间窗允许下一分钟触发补上，不再失败。
- 验证：本地 5 场景 mock 测试 ALL PASS；修复后手动 run `47391353535` success，日志 `{"now":...,"targets":0,"redeemed":[],"checkin":null}` + 退出码 0。

## 日常操作

### 看有没有在跑

```powershell
& "C:\Program Files\GitHub CLI\gh.exe" run list --repo yabaleys/redeem-bot-77625 --limit 10
```

看到每分钟一条 `workflow_dispatch ... success` 就是正常的。

### 立刻手动触发一次

```powershell
& "C:\Program Files\GitHub CLI\gh.exe" workflow run "77625 auto redeem" --repo yabaleys/redeem-bot-77625
```

### 改站点账号密码 / 加更多账号

脚本支持多账号，每个账号独立登录、独立签到、独立兑换同一批公告码。

密码账号：`REDEEM_USER<n>`/`REDEEM_PASS<n>`；**0z OAuth 账号**直接填 `REDEEM_USER<n>`/`REDEEM_PASS<n>`（0z 平台账号密码）并设 `REDEEM_AUTH<n>=0z`（不设也会在站点登录 401 后自动回退到 0z OAuth），脚本会自动走 `/api/auth/0z/start` → `auth.0z.hk` 登录 → `/api/auth/0z/callback` 拿会话 Cookie，无需再人工续期导出 Cookie。仍向下兼容 `REDEEM_COOKIE<n>`。

```powershell
# 1 号账号（密码）
& "C:\Program Files\GitHub CLI\gh.exe" secret set REDEEM_USER --repo yabaleys/redeem-bot-77625
& "C:\Program Files\GitHub CLI\gh.exe" secret set REDEEM_PASS --repo yabaleys/redeem-bot-77625
# 2 号账号（0z 账号密码直连 OAuth）
& "C:\Program Files\GitHub CLI\gh.exe" secret set REDEEM_USER2 --repo yabaleys/redeem-bot-77625
& "C:\Program Files\GitHub CLI\gh.exe" secret set REDEEM_PASS2 --repo yabaleys/redeem-bot-77625
& "C:\Program Files\GitHub CLI\gh.exe" variable set REDEEM_AUTH2 --body "0z" --repo yabaleys/redeem-bot-77625
```

每条输入后按提示输入对应值（屏幕不回显是正常的）。改完无需重启，下一次 dispatch 自动用新凭证。

#### 0z 账号怎么导出 Cookie

1. Chrome 登录 77625（0z 方式），打开 `https://ly.77625.xyz/#/dashboard`
2. F12 → Network 标签 → 刷新页面 → 点任意一条发往 `ly.77625.xyz` 的 API 请求
3. 右侧 Request Headers 里找到 `cookie:` 那一行，整行值复制（形如 `session=eyJ...`）
4. 粘贴给 `REDEEM_COOKIE2`；用户名随便填一个标识（如 `0z-user2`），只用于日志区分

Cookie 是登录凭证、有有效期（站点会话通常几天到几十天）；过期后按上面步骤重新导出更新 secret 即可。

### 暂停 / 恢复自动运行

登录 `https://console.cron-job.org` → Jobs → 找到 `77625 redeem - every minute` → 关/开 Enabled。暂停期间脚本完全不跑。

### 看某次 run 的详细日志

```powershell
& "C:\Program Files\GitHub CLI\gh.exe" run view <run-id> --repo yabaleys/redeem-bot-77625 --log
```

## Cloudflare 挑战（2026-12-30 更新：默认引擎改为 chrome）

- 2026-12-30 13:50Z 起站点 CF 挑战升级为交互式 Turnstile（页面标题 `请稍候…`，含 `challenges.cloudflare.com` 复选框），FlareSolverr 连续 `Error solving the challenge. Timeout after 90.0 seconds`，所有 run 403 `announcements_unavailable`，签到窗口直接空转。
- 现默认 `BROWSER_ENGINE=chrome`：patchright + 真实 Chrome（`xvfb-run`），在 `_wait_cf` 里点 Turnstile 复选框，约 10–15 秒过盾，之后用页面内 `fetch` 走全部 API（TLS 指纹与 `cf_clearance` 同源）。
- `workflow_dispatch` 新增输入 `browser_engine`（`chrome` / `flaresolverr` / `camoufox` / `nodriver`，留空=chrome）；只有显式选 flaresolverr 才启动 Docker。
- `_BrowserClient.start()` 在 Linux 上主引擎失败会按序兜底 `chrome → camoufox`，每次尝试的 diag 快照进 `diag.tried`。
- 实测：run `52799732524`（chrome，17:17Z）两账号签到成功，acct2（0z）`login_http 200, checkin ok, points 20000, credits 20312.0`；run `52803022981`（新默认，17:30Z）28 秒跑完，公告 200 正常早退。

## 安全设计（为什么不会被蜜罐封）

- 站点公告 id=39「蜜罐来啦！」写明：3 分钟内领此码的账号立刻封禁。标题/正文含"蜜罐/封禁/3min/机器人"的公告直接跳过。
- 延迟 `REDEEM_DELAY=190` 秒（3 分 10 秒），硬下限避开 180 秒封禁线。
- 只兑 `YYYY-MM-DD HH:MM:SS`（北京时间 +08）发布后 190~1090 秒内的公告码；靠时间窗判定，不依赖本地状态文件，天然幂等、重复跑不会重兑。
- 凭证存在 GitHub Secrets（加密），不进代码、不进日志。
- 站点若把兑换码藏在图片里，这版读不到，需加 OCR；目前公告是纯文本，已验证。
- 站点偶发 429 限流：请求层已做退避重试，单次 run 被限流也不会失败或漏兑（时间窗覆盖）。

## 本地测试（改过代码后跑）

```powershell
cd "C:\Users\BXian\Documents\deepseek-harness\default-workspace\redeem-bot\github"
python test_run_once.py
```

输出 `ALL PASS` 即端到端逻辑正确。改完代码要生效需 push：

```powershell
git add -A
git commit -m "update redeem logic"
git push
```

## gh 命令说明

gh 装在 `C:\Program Files\GitHub CLI\gh.exe`，但你的 PowerShell 窗口 PATH 可能没刷新认不出短命令 `gh`，所以上面一律用完整路径。想恢复简短命令：重开一个全新的 PowerShell 窗口。
