#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地假站点端到端验证 run_once.py：
兑换时间窗/蜜罐过滤 + 签到触发/幂等 + 429 限流退避重试。"""
import sys, os, json, time, io, contextlib, threading
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TZ8 = 8 * 3600
def cn_str(age_sec):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(int(time.time()) - age_sec + TZ8))

ANN = [
    {"id": 1, "title": "正常公告", "content": "兑换码 ABCDEFGH1234（测试）", "created_at": cn_str(300)},
    {"id": 2, "title": "太新", "content": "ABCDEFGH5678", "created_at": cn_str(60)},
    {"id": 3, "title": "太旧", "content": "ABCDEFGH9012", "created_at": cn_str(5000)},
    {"id": 4, "title": "蜜罐来啦！", "content": "3min内领取封禁 ZZZZZZ111111", "created_at": cn_str(300)},
    {"id": 5, "title": "纯数字", "content": "123456789012", "created_at": cn_str(300)},
]
STATE = {"redeemed": [], "login": 0, "checked": False, "checkin_calls": 0,
         "force_already_400": False, "ann_429_once": False, "ann_429_sent": False}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def _send(self, code, obj, headers=None):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)
    def do_GET(self):
        if self.path.startswith("/api/public/announcements"):
            if STATE["ann_429_once"] and not STATE["ann_429_sent"]:
                STATE["ann_429_sent"] = True
                self._send(429, {"detail": "too many"}, {"Retry-After": "1"})
                return
            self._send(200, {"announcements": ANN})
        elif self.path.startswith("/api/auth/me"):
            self._send(200 if STATE["login"] else 401, {
                "ok": bool(STATE["login"]),
                "checkin_enabled": True,
                # force_already_400 模拟字段未刷新但服务端已签的竞态
                "checked_in_today": STATE["checked"] and not STATE["force_already_400"],
                "checkin_points": 5,
            })
        else:
            self._send(404, {})
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n).decode("utf-8", "replace")
        if self.path.startswith("/api/auth/login"):
            STATE["login"] = 1
            self._send(200, {"ok": True})
        elif self.path.startswith("/api/account/redeem"):
            STATE["redeemed"].append(json.loads(body)["code"])
            self._send(200, {"points": 10})
        elif self.path.startswith("/api/account/checkin"):
            assert body == "", "checkin must be a bodyless POST like the frontend"
            if STATE["force_already_400"]:
                self._send(400, {"detail": "今日已签到"})
                return
            STATE["checkin_calls"] += 1
            STATE["checked"] = True
            self._send(200, {"points": 5, "credits": STATE["checkin_calls"] * 5})
        else:
            self._send(404, {})

srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]

os.environ["REDEEM_BASE"] = "http://127.0.0.1:%d" % port
os.environ["REDEEM_USER"] = "testuser"
os.environ["REDEEM_PASS"] = "testpass"
os.environ["REDEEM_DELAY"] = "190"
os.environ["REDEEM_WINDOW"] = "900"
# 让当前 UTC 小时永远落在签到窗口内（CHECKIN_MIN=60 => 任意分钟命中）
os.environ["CHECKIN_UTC_HOURS"] = str(time.gmtime().tm_hour)
os.environ["CHECKIN_WINDOW_MIN"] = "60"

import run_once

def invoke():
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        run_once.main()
    return json.loads(buf.getvalue().strip())

# 第 1 次：未签到 + 窗口内 -> 应签到成功，且只兑目标码
d1 = invoke()
print("run1:", json.dumps(d1, ensure_ascii=False))
assert d1["targets"] == 1, "应识别 1 个目标公告"
assert d1["checkin"]["attempted"] is True and d1["checkin"]["ok"] is True, "窗口内应成功签到"
assert STATE["checkin_calls"] == 1
assert STATE["redeemed"] == ["ABCDEFGH1234"], "只应兑换窗口内、非蜜罐、非纯数字的那一码"

# 第 2 次：服务端已签到 -> 不应再 POST
d2 = invoke()
print("run2:", json.dumps(d2, ensure_ascii=False))
assert d2["checkin"] == {"attempted": False, "reason": "already"}, "已签到应跳过"
assert STATE["checkin_calls"] == 1, "已签到不得重复 POST"

# 第 3 次：模拟不在签到窗口 -> checkin 为 None，兑换照常
run_once.CHECKIN_HOURS = "-1"
d3 = invoke()
print("run3:", json.dumps(d3, ensure_ascii=False))
assert d3["checkin"] is None, "窗口外不签到"
assert d3["targets"] == 1, "窗口外兑换逻辑不受影响"

# 第 4 次：竞态——me 显示未签，但服务端返回 400 已签到 -> 按幂等成功处理
run_once.CHECKIN_HOURS = str(time.gmtime().tm_hour)
STATE["force_already_400"] = True
d4 = invoke()
print("run4:", json.dumps(d4, ensure_ascii=False))
assert d4["checkin"] == {"attempted": True, "ok": True, "reason": "already_server"}, \
    "服务端 400 已签到应按幂等成功处理"

# 第 5 次：拉公告首次 429(带 Retry-After) -> 退避重试后成功，不产生整体失败
STATE["force_already_400"] = False
STATE["checked"] = True   # 已签，跳过签到分支，专测公告重试
STATE["ann_429_once"] = True
d5 = invoke()
print("run5:", json.dumps(d5, ensure_ascii=False))
assert STATE["ann_429_sent"] is True, "应至少触发一次 429"
assert d5.get("targets") == 1, "429 重试后应成功拉到公告"
assert "skipped" not in d5, "429 重试成功后不应跳过"

srv.shutdown()
print("ALL PASS")
