#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""云端一次性探针：真实跑一遍「过盾 -> 拉公告 -> 提取码 -> 登录 -> 兑换」全链路。
不跳过蜜罐、不在 3 分钟内兑换；没有窗口内的码时对最新码试兑一次以证明接口可达。
只打印状态与短 body，不打印完整凭证/码。"""
import sys, os, json, time
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
import run_once as R

out = {"now": int(time.time())}
bc = R._BrowserClient()
ok = bc.start(wait_sec=int(os.environ.get("FLARE_WAIT", "120")))
out["start_ok"] = ok
out["engine"] = bc.diag.get("engine")
out["diag_final"] = bc.diag.get("final")
print("PROBE_STAGE start_ok=%s engine=%s final=%s" % (
    ok, bc.diag.get("engine"), bc.diag.get("final")), flush=True)
if not ok:
    print("PROBE_RESULT " + json.dumps(out, ensure_ascii=False), flush=True)
    bc.close()
    sys.exit(1)

st, body = R.get(bc, "/api/public/announcements")
out["ann_status"] = st
print("PROBE_STAGE announcements status=%s" % st, flush=True)
if st != 200:
    print("PROBE_RESULT " + json.dumps(out, ensure_ascii=False), flush=True)
    bc.close()
    sys.exit(1)

anns = json.loads(body).get("announcements") or []
now = int(time.time())
out["ann_count"] = len(anns)
rows = []
for a in anns:
    codes = R.extract_codes(a.get("content", ""))
    ts = R.parse_cn(a.get("created_at", ""))
    age = (now - ts) if ts else None
    rows.append({"id": a.get("id"), "title": a.get("title"),
                 "created_at": a.get("created_at"), "age_sec": age,
                 "codes": len(codes), "honeypot": R.is_honeypot(a),
                 "in_window": bool(codes and age is not None and R.DELAY <= age <= R.DELAY + R.WINDOW and not R.is_honeypot(a))})
    print("PROBE_ANN " + json.dumps(rows[-1], ensure_ascii=False), flush=True)
out["announcements"] = rows

accts = R.load_accounts()
out["account_count"] = len(accts)
if not accts:
    print("PROBE_RESULT " + json.dumps(out, ensure_ascii=False), flush=True)
    bc.close()
    sys.exit(2)

acct = accts[0]
bc.reset_session(acct.get("cookie", ""))
st_login, _ = R.post(bc, "/api/auth/login",
                     {"username": acct["user"], "password": acct["pass"], "remember": True},
                     cookie=acct.get("cookie", ""))
st_me, me = R.get(bc, "/api/auth/me", cookie=acct.get("cookie", ""))
logged = st_me == 200 and "未登录" not in me
out["login_post_status"] = st_login
out["me_status"] = st_me
out["logged_in"] = logged
print("PROBE_STAGE login post=%s me=%s logged_in=%s" % (st_login, st_me, logged), flush=True)

if not logged:
    print("PROBE_RESULT " + json.dumps(out, ensure_ascii=False), flush=True)
    bc.close()
    sys.exit(1)

# 兑换：优先窗口内的真实码；没有就对最新一条非蜜罐公告的码试兑一次（多半过期，用来证明接口可达）
trials = []
for a in anns:
    ts = R.parse_cn(a.get("created_at", ""))
    age = (now - ts) if ts else None
    codes = R.extract_codes(a.get("content", ""))
    if not codes or R.is_honeypot(a) or age is None:
        continue
    if age < R.DELAY:      # 3 分钟内是蜜罐封禁线，绝不兑
        continue
    for c in codes[:1]:
        trials.append({"aid": a.get("id"), "age": age, "full": c, "masked": c[:4] + "..."})

if not trials:
    out["redeem"] = {"skipped": "no_eligible_code"}
    print("PROBE_STAGE redeem skipped: no eligible code", flush=True)
else:
    t = trials[0]
    st_r, rb = R.post(bc, "/api/account/redeem", {"code": t["full"]}, cookie=acct.get("cookie", ""))
    out["redeem"] = {"aid": t["aid"], "age": t["age"], "code": t["masked"], "status": st_r, "body": rb[:200]}
    print("PROBE_STAGE redeem aid=%s status=%s body=%s" % (t["aid"], st_r, rb[:160]), flush=True)

print("PROBE_RESULT " + json.dumps(out, ensure_ascii=False), flush=True)
bc.close()
