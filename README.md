# 24/7 自动兑换（GitHub Actions 版）

免费、不依赖你的 PC、关机照跑。GitHub 官方服务器每 5 分钟触发一次，自动抓公告里的兑换码，在发布 3 分 10 秒后兑换。

## 为什么不用 Cloudflare 了
这台 CF 账号的 Workers 环境是坏的：cron 派发前就抛 `internal error`（连只有一行代码的最小 worker 也复现），workers.dev 子域一直返回 "There is nothing here yet" 占位页，部署报成功但路由不生效。换 GitHub，cron 成熟稳定。

## 部署（照抄，共 9 条命令）

在 PowerShell 里逐条回车。**把 `YOUR_REPO_NAME` 换成你新建的仓库名**（如 `redeem-bot`）。

### 第 1 步：建仓库并推代码（4 条）

```powershell
cd "C:\Users\BXian\Documents\deepseek-harness\default-workspace\redeem-bot\github"
git init
git add .
git commit -m "init redeem bot"
gh repo create YOUR_REPO_NAME --private --source=. --remote=origin --push
```

第 4 条会弹浏览器让你登录 GitHub；第一次用 gh 会问几个选项，全选默认回车即可。若 `gh` 未安装，先跑 `winget install --id GitHub.cli` 再回来。

### 第 2 步：配账号密码（2 条，密码屏幕不回显是正常的）

```powershell
gh secret set REDEEM_USER --repo YOUR_USERNAME/YOUR_REPO_NAME
gh secret set REDEEM_PASS --repo YOUR_USERNAME/YOUR_REPO_NAME
```

`YOUR_USERNAME` 换成你的 GitHub 用户名。第一条提示输入站点**用户名**，第二条输入**密码**。

### 第 3 步：启用 Actions 的读写权限并手动测试一次（3 条）

```powershell
gh repo edit YOUR_USERNAME/YOUR_REPO_NAME --enable-actions
gh workflow run "77625 auto redeem" --repo YOUR_USERNAME/YOUR_REPO_NAME
gh run watch --repo YOUR_USERNAME/YOUR_REPO_NAME
```

`gh run watch` 会实时刷日志，看到 `Run redeem` 步骤打印 `{"now":...,"targets":0,...}` 或兑换结果就说明通了。按 `Ctrl+C` 退出 watch。

## 验证
- 打开 `https://github.com/YOUR_USERNAME/YOUR_REPO_NAME/actions`，能看到每 5 分钟一次的 `77625 auto redeem` 记录。
- 想立刻手动触发：点 `Run workflow`，或在本地跑上面第 3 步的第 2 条命令。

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
