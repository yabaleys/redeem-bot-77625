#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""77625 公告兑换码自动兑换 - 单次运行版（GitHub Actions 用）。
每次触发跑一遍：拉公告 -> 只对发布时间在 [延迟, 延迟+窗口] 内的非蜜罐公告兑换。
无本地状态文件：靠 created_at 时间窗判定，天然幂等抗重复触发。
"""
import sys, os, json, re, time, calendar, http.cookiejar, urllib.request

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

BASE = os.environ.get("REDEEM_BASE", "https://ly.77625.xyz").rstrip("/")
DELAY = int(os.environ.get("REDEEM_DELAY", "190"))    # >=185s，避开 3min 蜜罐封禁
WINDOW = int(os.environ.get("REDEEM_WINDOW", "900"))  # 覆盖 cron 间隔，确保每条公告命中一次
USER = os.environ.get("REDEEM_USER", "")
PASS = os.environ.get("REDEEM_PASS", "")
TZ8 = 8 * 3600
UA = {"User-Agent": "redeem-gh/1.0", "Content-Type": "application/json"}

CODE_RE = re.compile(r"\b[A-Z0-9]{12}\b")
HP_KEYS = ("蜜罐", "封禁", "3min", "3分钟", "3 min", "机器人", "反机器人")


def parse_cn(s):
    """'YYYY-MM-DD HH:MM:SS'(北京+08) -> UTC epoch 秒"""
    try:
        t = time.strptime((s or "").strip(), "%Y-%m-%d %H:%M:%S")
        return calendar.timegm(t) - TZ8
    except Exception:
        return None


def extract_codes(content):
    out = []
    for m in CODE_RE.findall(content or ""):
        if m.isdigit():
            continue
        if m not in out:
            out.append(m)
    return out


def is_honeypot(a):
    text = (a.get("title", "") or "") + " " + (a.get("content", "") or "")
    return any(k in text for k in HP_KEYS)


def opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))


def get(op, path, timeout=20):
    with op.open(urllib.request.Request(BASE + path, headers=UA), timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def post(op, path, obj, timeout=20):
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, headers=UA)
    with op.open(req, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def main():
    now = int(time.time())
    op = opener()

    st, body = get(op, "/api/public/announcements")
    if st != 200:
        raise RuntimeError("announcements HTTP %d" % st)
    anns = (json.loads(body).get("announcements") or [])

    targets = []
    for a in anns:
        ts = parse_cn(a.get("created_at", ""))
        if ts is None:
            continue
        age = now - ts
        if DELAY <= age <= DELAY + WINDOW:
            codes = extract_codes(a.get("content", ""))
            if codes and not is_honeypot(a):
                targets.append((a.get("id"), age, codes))

    if not targets:
        print(json.dumps({"now": now, "targets": 0, "redeemed": []}, ensure_ascii=False))
        return

    if not USER or not PASS:
        raise RuntimeError("REDEEM_USER / REDEEM_PASS 未配置")

    post(op, "/api/auth/login", {"username": USER, "password": PASS, "remember": True})
    st, me = get(op, "/api/auth/me")
    if st != 200 or "未登录" in me:
        raise RuntimeError("登录失败")

    redeemed = []
    for aid, age, codes in targets:
        for c in codes:
            rec = {"announcement": aid, "code": c[:4] + "...", "age_sec": age}
            try:
                st, rbody = post(op, "/api/account/redeem", {"code": c})
                rec.update({"status": st, "body": rbody[:160]})
            except Exception as e:
                rec["error"] = str(e)[:160]
            redeemed.append(rec)

    print(json.dumps({"now": now, "targets": len(targets), "redeemed": redeemed}, ensure_ascii=False))


if __name__ == "__main__":
    main()
