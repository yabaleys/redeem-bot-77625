#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""77625 公告兑换码自动兑换 + 每日签到 - 单次运行版（GitHub Actions 用）。
每次触发跑一遍：拉公告 -> 只对发布时间在 [延迟, 延迟+窗口] 内的非蜜罐公告兑换。
签到：每天在若干 UTC 小时的前 10 分钟内尝试，服务端按 checked_in_today 幂等。
无本地状态文件：靠 created_at 时间窗判定，天然幂等抗重复触发。
"""
import sys, os, json, re, time, calendar, http.cookiejar, urllib.request, urllib.error

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

BASE = os.environ.get("REDEEM_BASE", "https://ly.77625.xyz").rstrip("/")
DELAY = int(os.environ.get("REDEEM_DELAY", "190"))    # >=185s，避开 3min 蜜罐封禁
WINDOW = int(os.environ.get("REDEEM_WINDOW", "900"))  # 覆盖 cron 间隔，确保每条公告命中一次
USER = os.environ.get("REDEEM_USER", "")
PASS = os.environ.get("REDEEM_PASS", "")
TZ8 = 8 * 3600
UA = {"User-Agent": "redeem-gh/1.0", "Content-Type": "application/json"}

# 签到尝试窗口：UTC 小时列表 + 该小时前 N 分钟。默认 UTC 0/6/12 点前 10 分钟
# = 北京 08:00/14:00/20:00 附近，三个窗口互相兜底，服务端 checked_in_today 幂等。
CHECKIN_HOURS = os.environ.get("CHECKIN_UTC_HOURS", "0,6,12")
CHECKIN_MIN = int(os.environ.get("CHECKIN_WINDOW_MIN", "10"))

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


def in_checkin_window(now):
    t = time.gmtime(now)
    hours = set()
    for x in CHECKIN_HOURS.split(","):
        x = x.strip()
        if x.lstrip("-").isdigit():
            hours.add(int(x))
    return t.tm_hour in hours and t.tm_min < CHECKIN_MIN


def opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))


RETRIES = int(os.environ.get("REDEEM_RETRIES", "3"))


def _request(op, req, timeout=20):
    """统一 HTTP 请求：429/503 按 Retry-After 退避重试；其余状态码回 (code, body)
    交给调用方判定，不让 urllib 的异常冒泡成整 run 失败。"""
    last = (0, "")
    for i in range(RETRIES):
        try:
            with op.open(req, timeout=timeout) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            last = (e.code, body)
            if e.code in (429, 503) and i < RETRIES - 1:
                try:
                    ra = int(e.headers.get("Retry-After", "0") or "0")
                except Exception:
                    ra = 0
                time.sleep(min(max(ra, 2 ** i), 30))
                continue
            return e.code, body
        except Exception as e:
            last = (0, str(e)[:160])
            if i < RETRIES - 1:
                time.sleep(2 ** i)
                continue
            return last
    return last


def get(op, path, timeout=20):
    return _request(op, urllib.request.Request(BASE + path, headers=UA), timeout)


def post(op, path, obj=None, timeout=20):
    """obj=None -> 无 body 的 POST（与前端 API.post('/api/account/checkin') 一致：
    body 为 undefined 时不设 content-type、不带 body）。obj 为 dict 则发 JSON。"""
    headers = dict(UA)
    if obj is None:
        headers.pop("Content-Type", None)
        req = urllib.request.Request(BASE + path, headers=headers, method="POST")
    else:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(BASE + path, data=data, headers=headers, method="POST")
    return _request(op, req, timeout)


def do_checkin(op):
    """签到窗口内调用；返回状态字典，任何异常都吞掉不影响兑换。"""
    try:
        st, me_body = get(op, "/api/auth/me")
        if st != 200 or "未登录" in me_body:
            return {"attempted": False, "reason": "not_logged_in"}
        me = json.loads(me_body)
        if me.get("checkin_enabled", True) is False:
            return {"attempted": False, "reason": "disabled"}
        if me.get("checked_in_today", False):
            return {"attempted": False, "reason": "already"}
        st, rb = post(op, "/api/account/checkin")
        d = json.loads(rb) if rb else {}
        # 服务端偶发竞态：字段未刷新但已签到，400 也按幂等处理，不算失败
        if st == 400 and ("已签" in rb or "重复" in rb or "checked" in rb.lower()):
            return {"attempted": True, "ok": True, "reason": "already_server"}
        return {"attempted": True, "ok": st == 200,
                "points": d.get("points"), "credits": d.get("credits")}
    except Exception as e:
        return {"attempted": True, "ok": False, "error": str(e)[:160]}


def main():
    now = int(time.time())
    op = opener()
    result = {"now": now, "targets": 0, "redeemed": [], "checkin": None}

    st, body = get(op, "/api/public/announcements")
    if st != 200:
        # 429/503 重试后仍失败：时间窗 900s 允许下次触发补上，正常退出不发失败邮件
        print(json.dumps({"now": now, "skipped": "announcements_unavailable",
                          "status": st, "detail": body[:160]}, ensure_ascii=False))
        return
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
    result["targets"] = len(targets)

    win = in_checkin_window(now)
    if not targets and not win:
        print(json.dumps(result, ensure_ascii=False))
        return

    if not USER or not PASS:
        raise RuntimeError("REDEEM_USER / REDEEM_PASS 未配置")

    post(op, "/api/auth/login", {"username": USER, "password": PASS, "remember": True})
    st, me = get(op, "/api/auth/me")
    if st != 200 or "未登录" in me:
        raise RuntimeError("登录失败")

    if win:
        result["checkin"] = do_checkin(op)

    for aid, age, codes in targets:
        for c in codes:
            rec = {"announcement": aid, "code": c[:4] + "...", "age_sec": age}
            try:
                st, rbody = post(op, "/api/account/redeem", {"code": c})
                rec.update({"status": st, "body": rbody[:160]})
            except Exception as e:
                rec["error"] = str(e)[:160]
            result["redeemed"].append(rec)

    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
