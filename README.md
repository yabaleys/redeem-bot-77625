# 24/7 自动兑换（GitHub Actions 版）

免费、不依赖你的 PC、关机照跑。GitHub 官方服务器每 5 分钟触发一次，自动抓公告里的兑换码，在发布 3 分 10 秒后兑换。

## 为什么不用 Cloudflare 了
这台 CF 账号的 Workers 环境是坏的：cron 派发前就抛 `internal error`（连只有一行代码的最小 worker 也复现），workers.dev 子域一直返回 "There is nothing here yet" 占位页，部署报成功但路由不生效。换 GitHub，cron 成熟稳定。

## gh 已装好但当前 PATH 没刷新
gh 装在 `C:\Program Files\GitHub CLI\gh.exe`，但新开的 PowerShell 仍认不出 `gh`。所以下面命令一律用**完整路径** `& "C:\Program Files\GitHub CLI\gh.exe"`，保证能跑。想恢复简短的 `gh`：重开一次全新的 PowerShell 窗口，或把 `C:\Program Files\GitHub CLI` 加进用户 PATH 后重开。

## 部署（照抄）

把 `YOUR_REPO_NAME` 换成你要新建的仓库名（如 `redeem-bot`），`YOUR_USERNAME` 换成你的 GitHub 用户名。所有命令在 `github` 目录下跑。

### 第 0 步：确认上一次的 commit 成功了

```powershell
cd "C:\Users\BXian\Documents\deepseek-harness\default-workspace\redeem-bot\github"
git log --oneline
```

看到 `init redeem bot` 就行。若报 `nothing to commit`，说明已提交过，跳过。

### 第 1 步：登录 GitHub（一次）

```powershell
& "C:\Program Files\GitHub CLI\gh.exe" auth login
```

依次选：`GitHub.com` → `HTTPS` → `Login with a web browser`，复制它给的一次性码，在弹出的浏览器粘贴授权。

### 第 2 步：建仓库并推代码

```powershell
& "C:\Program Files\GitHub CLI\gh.exe" repo create YOUR_REPO_NAME --private --source=. --remote=origin --push
```

### 第 3 步：配站点账号密码（屏幕不回显是正常的）

```powershell
& "C:\Program Files\GitHub CLI\gh.exe" secret set REDEEM_USER --repo YOUR_USERNAME/YOUR_REPO_NAME
& "C:\Program Files\GitHub CLI\gh.exe" secret set REDEEM_PASS --repo YOUR_USERNAME/YOUR_REPO_NAME
```

第一条提示输入站点**用户名**，第二条输入**密码**。

### 第 4 步：手动测试一次

```powershell
& "C:\Program Files\GitHub CLI\gh.exe" workflow run "77625 auto redeem" --repo YOUR_USERNAME/YOUR_REPO_NAME
& "C:\Program Files\GitHub CLI\gh.exe" run watch --repo YOUR_USERNAME/YOUR_REPO_NAME
```

私仓的 Actions 默认就是启用的，不用额外开。`gh run watch` 会实时刷日志，看到 `Run redeem` 步骤打印 `{"now":...,"targets":0,"redeemed":[]}` 或兑换结果就通了。按 `Ctrl+C` 退出 watch。

## 验证
- 打开 `https://github.com/YOUR_USERNAME/YOUR_REPO_NAME/actions`，能看到每 5 分钟一次的 `77625 auto redeem` 记录。
- 想立刻手动触发：点页面上的 `Run workflow`，或重跑第 4 步的命令。

## 安全设计（为什么不会被蜜罐封）
- 站点公告 id=39「蜜罐来啦！」写明：3 分钟内领此码的账号立刻封禁。标题/正文含"蜜罐/封禁/3min/机器人"的公告直接跳过。
- 延迟 `REDEEM_DELAY=190` 秒（3 分 10 秒），硬下限避开 180 秒封禁线。
- 只兑 `YYYY-MM-DD HH:MM:SS`（北京时间 +08）发布后 190~1090 秒内的公告码；每 5 分钟一轮，每条公告只命中一个窗口，天然幂等。
- 凭证存在 GitHub Secrets（加密），不进代码、不进日志。
- 站点若把兑换码藏在图片里，这版读不到，需加 OCR；目前公告是纯文本，已验证。

## 本地测试
```powershell
cd "C:\Users\BXian\Documents\deepseek-harness\default-workspace\redeem-bot\github"
python test_run_once.py
```
输出 `ALL PASS` 即端到端逻辑正确（已在本机跑通）。
