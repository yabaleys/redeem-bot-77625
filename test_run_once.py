#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地假站点端到端验证 run_once.py：只兑时间窗内的非蜜罐非纯数字码。"""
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
STATE = {"redeemed": [], "login": 0}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def _send(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)
    def do_GET(self):
        if self.path.startswith("/api/public/announcements"):
            self._send(200, {"announcements": ANN})
        elif self.path.startswith("/api/auth/me"):
            self._send(200 if STATE["login"] else 401, {"ok": bool(STATE["login"])})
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

import run_once
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    run_once.main()
out = buf.getvalue()
srv.shutdown()

print("output:", out.strip())
print("redeemed:", STATE["redeemed"])
assert STATE["redeemed"] == ["ABCDEFGH1234"], "只应兑换窗口内、非蜜罐、非纯数字的那一码"
assert '"targets": 1' in out, "应识别 1 个目标公告"
print("ALL PASS")
