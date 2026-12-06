#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""探测 77625 是否解除对机房 IP 的 Cloudflare Managed Challenge。
放行 -> 恢复 cron-job.org 主任务（enabled=true），下一分钟主流程自动恢复。
仍被挡 -> 什么都不做，等下次探测。用 GitHub Actions 跑，IP 与主任务同环境。
"""
import sys, os, json, time, urllib.request, urllib.error

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

BASE = os.environ.get("REDEEM_BASE", "https://ly.77625.xyz").rstrip("/")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
      "Referer": BASE + "/", "Accept": "application/json"}
CJ_API = "https://api.cron-job.org/"
JOB_ID = os.environ.get("CRONJOB_JOB_ID", "9005874")
CJ_KEY = os.environ.get("CRONJOB_API_KEY", "")


def cf_get_ann():
    for i in range(3):
        try:
            req = urllib.request.Request(BASE + "/api/public/announcements", headers=UA)
            r = urllib.request.urlopen(req, timeout=25)
            return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except Exception as e:
            if i < 2:
                time.sleep(2)
                continue
            return 0, str(e)[:160]


def cj_request(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Authorization": "Bearer " + CJ_KEY, "Accept": "application/json"}
    if data:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(CJ_API + path, data=data, headers=h, method=method)
    try:
        r = urllib.request.urlopen(req, timeout=25)
        return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def main():
    st, body = cf_get_ann()
    up = False
    if st == 200:
        try:
            up = "announcements" in json.loads(body)
        except Exception:
            up = False
    print(json.dumps({"probe_status": st, "site_up": up}, ensure_ascii=False))

    if not up:
        print("STILL_BLOCKED - cron stays paused, no action")
        return
    if not CJ_KEY:
        print("SITE_UP but CRONJOB_API_KEY missing - cannot resume automatically")
        return

    # 站点放行：把主任务 enabled 改回 true（schedule 没动过，仍是每分钟）
    st2, b2 = cj_request("PATCH", "jobs/" + JOB_ID, {"job": {"enabled": True}})
    print("RESUME_PATCH_HTTP", st2, b2[:200])
    st3, b3 = cj_request("GET", "jobs/" + JOB_ID)
    enabled = None
    try:
        d = json.loads(b3)
        dj = d.get("jobDetails") or d.get("job") or {}
        enabled = dj.get("enabled")
    except Exception:
        pass
    print("RESUME_VERIFY enabled=" + str(enabled))


if __name__ == "__main__":
    main()
