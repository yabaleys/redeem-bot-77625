#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地假站点端到端验证 run_once.py：
多账号独立兑换/签到 + 时间窗/蜜罐过滤 + 签到幂等 + 429 退避重试。"""
import sys, os, json, time, io, contextlib, threading
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.parse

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
# 每个账号独立状态：用 cookie 里的 session token 区分
STATE = {"ann_429_once": False, "ann_429_sent": False,
         "accts": {}, "cur": None}
for u in ("testuser", "testuser2"):
    STATE["accts"][u] = {"redeemed": [], "login": 0, "checked": False,
                         "checkin_calls": 0, "force_already_400": False}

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
    def who(self):
        c = self.headers.get("Cookie", "")
        if "0z_session_ok" in c:
            STATE["accts"]["testuser2"]["login"] = 1
            return "testuser2"
        if "testuser2" in c:
            STATE["accts"]["testuser2"]["login"] = 1
            return "testuser2"
        if "testuser" in c:
            STATE["accts"]["testuser"]["login"] = 1
            return "testuser"
        return STATE["cur"] or "testuser"
    def do_GET(self):
        if self.path.startswith("/api/public/announcements"):
            if STATE["ann_429_once"] and not STATE["ann_429_sent"]:
                STATE["ann_429_sent"] = True
                self._send(429, {"detail": "too many"}, {"Retry-After": "1"})
                return
            self._send(200, {"announcements": ANN})
        elif self.path.startswith("/api/auth/0z/start"):
            qs = urllib.parse.urlencode({
                "client_id": "cid_test",
                "redirect_uri": "http://127.0.0.1:%d/api/auth/0z/callback" % self.server.server_port,
                "response_type": "code",
                "scope": "openid profile email",
                "state": "st123",
                "code_challenge_method": "S256",
                "code_challenge": "ch123",
            })
            loc = "http://127.0.0.1:%d/login/oauth/authorize?%s" % (OZ_PORT, qs)
            self.send_response(303)
            self.send_header("Location", loc)
            self.send_header("Set-Cookie", "77625_0z_state=statecookie; HttpOnly; Path=/api/auth/0z")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path.startswith("/api/auth/0z/callback"):
            c = self.headers.get("Cookie", "")
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "77625_0z_state=statecookie" not in c or q.get("code") != ["ozcode999"] or q.get("state") != ["st123"]:
                self._send(400, {"detail": "bad_0z_callback"})
                return
            self.send_response(303)
            self.send_header("Location", "/#/dashboard")
            self.send_header("Set-Cookie", "77625_0z_state=; Max-Age=0; Path=/api/auth/0z")
            self.send_header("Set-Cookie", "session=0z_session_ok; HttpOnly; Path=/")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path.startswith("/api/auth/me"):
            u = self.who()
            s = STATE["accts"][u]
            self._send(200 if s["login"] else 401, {
                "ok": bool(s["login"]),
                "checkin_enabled": True,
                "checked_in_today": s["checked"] and not s["force_already_400"],
                "checkin_points": 5,
            })
        else:
            self._send(404, {})
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n).decode("utf-8", "replace")
        if self.path.startswith("/api/auth/login"):
            req_obj = json.loads(body)
            u = req_obj["username"]
            if u == "oz_only_user":
                self._send(401, {"detail": "用户名或密码错误"})
                return
            STATE["cur"] = u
            s = STATE["accts"].setdefault(u, {"redeemed": [], "login": 0, "checked": False,
                                             "checkin_calls": 0, "force_already_400": False})
            s["login"] = 1
            self._send(200, {"ok": True})
        elif self.path.startswith("/api/account/redeem"):
            u = self.who()
            STATE["accts"][u]["redeemed"].append(json.loads(body)["code"])
            self._send(200, {"points": 10})
        elif self.path.startswith("/api/account/checkin"):
            assert body == "", "checkin must be a bodyless POST like the frontend"
            u = self.who()
            s = STATE["accts"][u]
            if s["force_already_400"]:
                self._send(400, {"detail": "今日已签到"})
                return
            s["checkin_calls"] += 1
            s["checked"] = True
            self._send(200, {"points": 5, "credits": s["checkin_calls"] * 5})
        else:
            self._send(404, {})

srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]

class OzH(BaseHTTPRequestHandler):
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
        if self.path.startswith("/api/get-app-login"):
            self._send(200, {"status": "ok", "data": {"name": "77625", "organization": "bbs"}})
        else:
            self._send(404, {})
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        obj = json.loads(self.rfile.read(n).decode("utf-8", "replace"))
        if self.path.startswith("/api/login") and obj.get("username") == "oz_only_user" and obj.get("password") == "ozpass":
            self._send(200, {"status": "ok", "data": "ozcode999"})
        else:
            self._send(200, {"status": "error", "msg": "invalid password"})

oz_srv = ThreadingHTTPServer(("127.0.0.1", 0), OzH)
threading.Thread(target=oz_srv.serve_forever, daemon=True).start()
OZ_PORT = oz_srv.server_address[1]

os.environ["REDEEM_BASE"] = "http://127.0.0.1:%d" % port
os.environ["REDEEM_USER"] = "testuser"
os.environ["REDEEM_PASS"] = "testpass"
os.environ["REDEEM_USER2"] = "testuser2"
os.environ["REDEEM_COOKIE2"] = "session=testuser2-token"
os.environ["REDEEM_DELAY"] = "190"
os.environ["REDEEM_WINDOW"] = "900"
os.environ["REDEEM_ACCOUNT_GAP"] = "0"
# 让当前 UTC 小时永远落在签到窗口内（CHECKIN_MIN=60 => 任意分钟命中）
os.environ["CHECKIN_UTC_HOURS"] = str(time.gmtime().tm_hour)
os.environ["CHECKIN_WINDOW_MIN"] = "60"

import run_once

def invoke():
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        run_once.main()
    return json.loads(buf.getvalue().strip())

# 第 1 次：两个账号，均未签到 + 窗口内 -> 各自签到、各自兑同一码
d1 = invoke()
print("run1:", json.dumps(d1, ensure_ascii=False))
assert d1["targets"] == 1, "应识别 1 个目标公告"
assert len(d1["accounts"]) == 2, "应处理两个账号"
assert [a["label"] for a in d1["accounts"]] == ["acct1", "acct2"]
assert all(a["login"] for a in d1["accounts"]), "两个账号都应登录成功"
assert d1["accounts"][0]["auth"] == "password" and d1["accounts"][1]["auth"] == "cookie", \
    "1 号密码登录、2 号 cookie 登录"
assert all(a["checkin"]["ok"] for a in d1["accounts"]), "两个账号都应签到成功"
assert STATE["accts"]["testuser"]["redeemed"] == ["ABCDEFGH1234"]
assert STATE["accts"]["testuser2"]["redeemed"] == ["ABCDEFGH1234"], "第二账号也应独立兑换"
assert STATE["accts"]["testuser"]["checkin_calls"] == 1
assert STATE["accts"]["testuser2"]["checkin_calls"] == 1
assert len(d1["redeemed"]) == 2, "汇总应含两账号各一次兑换"

# 第 2 次：已签到 -> 均跳过签到，不重复 POST
d2 = invoke()
print("run2:", json.dumps(d2, ensure_ascii=False))
assert all(a["checkin"] == {"attempted": False, "reason": "already"} for a in d2["accounts"])
assert STATE["accts"]["testuser"]["checkin_calls"] == 1
assert STATE["accts"]["testuser2"]["checkin_calls"] == 1

# 第 3 次：窗口外 -> checkin None，兑换照常
run_once.CHECKIN_HOURS = "-1"
d3 = invoke()
print("run3:", json.dumps(d3, ensure_ascii=False))
assert all(a["checkin"] is None for a in d3["accounts"]), "窗口外不签到"
assert d3["targets"] == 1

# 第 4 次：竞态 400 已签到 -> 按幂等成功
run_once.CHECKIN_HOURS = str(time.gmtime().tm_hour)
STATE["accts"]["testuser"]["force_already_400"] = True
d4 = invoke()
print("run4:", json.dumps(d4, ensure_ascii=False))
assert d4["accounts"][0]["checkin"] == {"attempted": True, "ok": True, "reason": "already_server"}
assert d4["accounts"][1]["checkin"] == {"attempted": False, "reason": "already"}

# 第 5 次：公告 429 -> 重试成功
STATE["accts"]["testuser"]["force_already_400"] = False
STATE["ann_429_once"] = True
d5 = invoke()
print("run5:", json.dumps(d5, ensure_ascii=False))
assert STATE["ann_429_sent"] is True
assert d5.get("targets") == 1
assert "skipped" not in d5

# 第 6 次：代理 URL 解析 + CF 403 触发浏览器兜底路径（用假 _BrowserClient 验证隔离与调用链）
px = run_once.parse_proxy("socks5://u1:p%401@1.2.3.4:1080")
assert px == {"scheme": "socks5", "host": "1.2.3.4", "port": 1080, "user": "u1", "pass": "p@1"}
assert run_once.is_cf_challenge(403, "<html><title>Just a moment...</title></html>") is True
assert run_once.is_cf_challenge(200, "Just a moment...") is False

orig_get = run_once.get
orig_bc = run_once._BrowserClient
orig_should = run_once._should_try_browser

class FakeBrowser(orig_bc):
    instances = []
    def __init__(self):
        super().__init__()
        self.resets = []
        self.closed = False
        FakeBrowser.instances.append(self)
    def start(self, wait_sec=35):
        return True
    def reset_session(self, cookie_header=""):
        self.resets.append(cookie_header)
        STATE["cur"] = "testuser2" if "testuser2" in cookie_header else "testuser"
    def request(self, method, path, obj=None):
        if path == "/api/public/announcements":
            return 200, json.dumps({"announcements": ANN})
        if path == "/api/auth/login":
            STATE["cur"] = obj["username"]
            STATE["accts"][obj["username"]]["login"] = 1
            return 200, json.dumps({"ok": True})
        if path == "/api/auth/me":
            return 200, json.dumps({"ok": True, "checkin_enabled": True, "checked_in_today": True, "checkin_points": 5})
        if path == "/api/account/redeem":
            STATE["accts"][STATE["cur"]]["redeemed"].append(obj["code"])
            return 200, json.dumps({"points": 10})
        return 404, "{}"
    def close(self):
        self.closed = True

def cf_first_get(op, path, timeout=20, cookie=None):
    if not isinstance(op, orig_bc) and path == "/api/public/announcements":
        return 403, "<!DOCTYPE html><title>Just a moment...</title>"
    return orig_get(op, path, timeout=timeout, cookie=cookie)

try:
    run_once.get = cf_first_get
    run_once._BrowserClient = FakeBrowser
    run_once._should_try_browser = lambda: True
    d6 = invoke()
    print("run6:", json.dumps(d6, ensure_ascii=False))
    assert d6["targets"] == 1 and len(d6["accounts"]) == 2
    assert FakeBrowser.instances[0].resets == ["", "session=testuser2-token"]
    assert FakeBrowser.instances[0].closed is True
finally:
    run_once.get = orig_get
    run_once._BrowserClient = orig_bc
    run_once._should_try_browser = orig_should

# 第 7 次：0z OAuth 直连密码登录（REDEEM_AUTH2=0z 与 auto 401 自动回退）
run_once.OZ_BASE = "http://127.0.0.1:%d" % OZ_PORT
os.environ["REDEEM_USER2"] = "oz_only_user"
os.environ["REDEEM_PASS2"] = "ozpass"
os.environ["REDEEM_COOKIE2"] = ""
os.environ["REDEEM_AUTH2"] = "0z"
STATE["accts"]["testuser2"]["login"] = 0
STATE["accts"]["testuser2"]["checked"] = False
STATE["accts"]["testuser2"]["redeemed"] = []
d7 = invoke()
print("run7 (0z explicit):", json.dumps(d7, ensure_ascii=False))
assert d7["accounts"][1]["login"] is True
assert d7["accounts"][1]["auth"] == "0z"
assert d7["accounts"][1]["checkin"]["ok"] is True
assert STATE["accts"]["testuser2"]["redeemed"] == ["ABCDEFGH1234"]

os.environ["REDEEM_AUTH2"] = "auto"
STATE["accts"]["testuser2"]["login"] = 0
STATE["accts"]["testuser2"]["redeemed"] = []
d7b = invoke()
print("run7b (0z auto fallback):", json.dumps(d7b, ensure_ascii=False))
assert d7b["accounts"][1]["login"] is True
assert d7b["accounts"][1]["auth"] == "0z_auto"
assert STATE["accts"]["testuser2"]["redeemed"] == ["ABCDEFGH1234"]

# 第 8 次：FlareSolverr _BrowserClient 模式下的 _login_0z_fs
fs_bc = run_once._BrowserClient()
fs_bc._fs_ua = "Mozilla/5.0 TestFS"
fs_bc._fs_cookie_str = "cf_clearance=cfok"
fs_bc.reset_session("")
STATE["accts"]["testuser2"]["login"] = 0
STATE["accts"]["testuser2"]["redeemed"] = []
os.environ["REDEEM_AUTH2"] = "0z"
d8 = run_once.run_account(run_once.load_accounts()[1], [(1, 300, ["ABCDEFGH1234"])], True, browser_client=fs_bc)
print("run8 (fs 0z):", json.dumps(d8, ensure_ascii=False))
assert d8["login"] is True
assert d8["auth"] == "0z"
assert fs_bc._fs_jar.get("session") == "0z_session_ok"
assert "77625_0z_state" not in fs_bc._fs_jar
assert STATE["accts"]["testuser2"]["redeemed"] == ["ABCDEFGH1234"]

oz_srv.shutdown()
srv.shutdown()
print("ALL PASS")
