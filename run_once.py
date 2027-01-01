#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""77625 公告兑换码自动兑换 + 每日签到 - 单次运行版（GitHub Actions / 本地均可用）。
每次触发跑一遍：拉公告 -> 只对发布时间在 [延迟, 延迟+窗口] 内的非蜜罐公告兑换。
支持多账号：REDEEM_USER/REDEEM_PASS 为 1 号，REDEEM_USER2/REDEEM_PASS2、REDEEM_USER3/... 依次。
0z OAuth 账号支持直连 auth.0z.hk 自动完成 OAuth 登录（REDEEM_AUTH2=0z 或自动回退），也兼容 REDEEM_COOKIE2。
支持代理与 Cloudflare Managed Challenge 绕过：
- 设置 PROXY_URL（http://user:pass@host:port 或 socks5://user:pass@host:port）后所有请求走该代理。
- 遇到 CF 403 人机验证时，若处于本地环境或已配置 PROXY_URL（或 FORCE_BROWSER=1），
  自动启动真实 Chrome（patchright/playwright）通过 JS 挑战并在浏览器上下文内完成全部请求。
"""
import sys, os, json, re, time, base64, socket, struct, select, threading
import calendar, http.cookiejar, http.cookies, urllib.request, urllib.error, urllib.parse

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

BASE = os.environ.get("REDEEM_BASE", "https://ly.77625.xyz").rstrip("/")
OZ_BASE = os.environ.get("REDEEM_0Z_BASE", "https://auth.0z.hk").rstrip("/")
OZ_APP = os.environ.get("REDEEM_0Z_APP", "77625")
OZ_ORG = os.environ.get("REDEEM_0Z_ORG", "bbs")
DELAY = int(os.environ.get("REDEEM_DELAY", "190"))    # >=185s，避开 3min 蜜罐封禁
WINDOW = int(os.environ.get("REDEEM_WINDOW", "900"))  # 覆盖 cron 间隔，确保每条公告命中一次
USER = os.environ.get("REDEEM_USER", "")
PASS = os.environ.get("REDEEM_PASS", "")
PROXY_URL = os.environ.get("PROXY_URL", "").strip()
FORCE_BROWSER = os.environ.get("FORCE_BROWSER", "").strip() == "1"
# camoufox（改版 Firefox）| chrome（真实 Chrome，需已安装）| auto（Linux 优先 camoufox，失败回退 Chrome）
BROWSER_ENGINE = os.environ.get("BROWSER_ENGINE", "auto").strip().lower()
TZ8 = 8 * 3600
UA = {"User-Agent": "redeem-gh/1.0", "Content-Type": "application/json"}

# 签到尝试窗口：UTC 小时列表 + 该小时前 N 分钟。默认 UTC 16/4/12 点前 10 分钟
# = 北京 00:01 / 12:00 / 20:00 附近，三个窗口互相兜底，服务端 checked_in_today 幂等。
CHECKIN_HOURS = os.environ.get("CHECKIN_UTC_HOURS", "16,4,12")
CHECKIN_MIN = int(os.environ.get("CHECKIN_WINDOW_MIN", "10"))

CODE_RE = re.compile(r"(?<![A-Z0-9])[A-Z0-9]{12}(?![A-Z0-9])")
HP_KEYS = ("蜜罐", "封禁", "3min", "3分钟", "3 min", "机器人", "反机器人")
ACCOUNT_GAP = float(os.environ.get("REDEEM_ACCOUNT_GAP", "1"))
RETRIES = int(os.environ.get("REDEEM_RETRIES", "3"))


def parse_cn(s):
    """'YYYY-MM-DD HH:MM:SS'(北京+08) -> UTC epoch 秒"""
    try:
        t = time.strptime((s or "").strip(), "%Y-%m-%d %H:%M:%S")
        return calendar.timegm(t) - TZ8
    except Exception:
        return None


def extract_codes(content):
    out = []
    text = content or ""
    # 1. 原文直接匹配 12 位字母数字码
    # 2. 逐行去掉中文干扰词（如"把我去掉"、"把握去掉"）后再匹配，应对混淆码
    candidates = [text]
    for line in text.splitlines():
        stripped = re.sub(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]+", "", line)
        if stripped != line:
            candidates.append(stripped)
    for chunk in candidates:
        for m in CODE_RE.findall(chunk):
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


def load_accounts():
    """按编号收集账号；遇到第一个既无用户名又无 cookie 的编号即停止。"""
    accounts = []
    ck1 = os.environ.get("REDEEM_COOKIE", "").strip()
    auth1 = (os.environ.get("REDEEM_AUTH", "").strip().lower() or "auto")
    if USER and (PASS or ck1):
        accounts.append({"label": "acct1", "user": USER, "pass": PASS,
                         "cookie": ck1, "auth": auth1})
    n = 2
    while True:
        u = os.environ.get("REDEEM_USER%d" % n, "").strip()
        p = os.environ.get("REDEEM_PASS%d" % n, "").strip()
        ck = os.environ.get("REDEEM_COOKIE%d" % n, "").strip()
        auth = (os.environ.get("REDEEM_AUTH%d" % n, "").strip().lower() or "auto")
        zu = os.environ.get("REDEEM_0Z_USER%d" % n, "").strip()
        zp = os.environ.get("REDEEM_0Z_PASS%d" % n, "").strip()
        if zu and zp and not p:
            u = u or zu
            p = zp
            auth = "0z"
        if not u or (not p and not ck):
            break
        accounts.append({"label": "acct%d" % n, "user": u, "pass": p, "cookie": ck, "auth": auth})
        n += 1
    return accounts


def parse_proxy(url):
    if not url:
        return None
    u = urllib.parse.urlparse(url)
    if not u.hostname or not u.port:
        return None
    return {
        "scheme": (u.scheme or "http").lower(),
        "host": u.hostname,
        "port": u.port,
        "user": urllib.parse.unquote(u.username) if u.username else None,
        "pass": urllib.parse.unquote(u.password) if u.password else None,
    }


def _proxy_auth_header(px):
    if px and px["user"] is not None:
        raw = ("%s:%s" % (px["user"], px["pass"] or "")).encode("utf-8")
        return "Basic " + base64.b64encode(raw).decode("ascii")
    return None


def opener():
    cj = http.cookiejar.CookieJar()
    handlers = [urllib.request.HTTPCookieProcessor(cj)]
    px = parse_proxy(PROXY_URL)
    if px and px["scheme"] in ("http", "https"):
        # urllib ProxyHandler 支持 http://user:pass@host:port
        handlers.append(urllib.request.ProxyHandler({"http": PROXY_URL, "https": PROXY_URL}))
    op = urllib.request.build_opener(*handlers)
    op._cj = cj
    return op


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _cookie_str_to_dict(cookie_str):
    jar = {}
    for part in (cookie_str or "").split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            k = k.strip()
            if k:
                jar[k] = v.strip()
    return jar


def _dict_to_cookie_str(jar):
    return "; ".join("%s=%s" % (k, v) for k, v in jar.items() if k)


def _absorb_set_cookies_from_headers(headers, jar):
    """解析响应头 Set-Cookie 写入 jar；空值或 max-age=0 时弹出。"""
    if not headers:
        return
    raw = []
    try:
        raw = headers.get_all("Set-Cookie") or []
    except Exception:
        v = headers.get("Set-Cookie")
        if v:
            raw = [v]
    for line in raw:
        try:
            first = line.split(";", 1)[0]
            if "=" not in first:
                continue
            k, v = first.split("=", 1)
            k, v = k.strip(), v.strip()
            if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
                v = v[1:-1]
            if not k:
                continue
            if v == "" or "max-age=0" in line.lower():
                jar.pop(k, None)
            else:
                jar[k] = v
        except Exception:
            pass


def _parse_0z_authorize_url(loc):
    """解析 Casdoor /login/oauth/authorize 跳转 URL，返回 (login_qs, redirect_uri, state)。"""
    parsed = urllib.parse.urlparse(loc)
    qs = urllib.parse.parse_qs(parsed.query)
    q1 = lambda k, d="": (qs.get(k) or [d])[0]
    client_id = q1("clientId") or q1("client_id")
    resp_type = q1("responseType") or q1("response_type", "code")
    redir_uri = q1("redirectUri") or q1("redirect_uri")
    scope = q1("scope", "openid profile email")
    state = q1("state")
    params = {
        "clientId": client_id,
        "responseType": resp_type,
        "redirectUri": redir_uri,
        "type": "code",
        "scope": scope,
        "state": state,
    }
    for k in ("nonce", "code_challenge_method", "code_challenge"):
        v = q1(k)
        if v:
            params[k] = v
    return urllib.parse.urlencode(params), redir_uri, state


def _oz_http_call(url, method="GET", data_obj=None, headers=None, use_proxy=True, no_redirect=False, timeout=20):
    handlers = []
    if no_redirect:
        handlers.append(_NoRedirect())
    px = parse_proxy(PROXY_URL) if use_proxy else None
    if px and px["scheme"] in ("http", "https"):
        handlers.append(urllib.request.ProxyHandler({"http": PROXY_URL, "https": PROXY_URL}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))
    op = urllib.request.build_opener(*handlers)
    body_bytes = None
    hdrs = dict(headers or {})
    if data_obj is not None:
        body_bytes = json.dumps(data_obj, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body_bytes, headers=hdrs, method=method)
    try:
        with op.open(req, timeout=timeout) as r:
            return r.status, r.headers, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode("utf-8", "replace")


def _casdoor_login_code(login_qs, loc_ref, user, password, ua_str):
    """向 auth.0z.hk 提交账号密码拿 OAuth authorization code。返回 (http_status, code, detail)。"""
    app_name, org_name = OZ_APP, OZ_ORG
    hdrs_get = {"User-Agent": ua_str, "Accept": "application/json, text/plain, */*", "Referer": loc_ref}
    for use_px in ([True, False] if PROXY_URL else [False]):
        try:
            st_app, _, body_app = _oz_http_call(
                OZ_BASE + "/api/get-app-login?" + login_qs,
                method="GET", headers=hdrs_get, use_proxy=use_px, timeout=15,
            )
            if st_app == 200:
                d_app = json.loads(body_app).get("data") or {}
                if isinstance(d_app, dict):
                    app_name = d_app.get("name") or app_name
                    org_name = d_app.get("organization") or org_name
            break
        except Exception:
            continue

    payload = {
        "application": app_name,
        "organization": org_name,
        "username": user,
        "password": password,
        "autoSignin": True,
        "type": "code",
        "signinMethod": "Password",
    }
    hdrs_post = {
        "User-Agent": ua_str,
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Origin": OZ_BASE,
        "Referer": loc_ref,
    }
    last = (0, "", "0z_login_unreachable")
    for use_px in ([True, False] if PROXY_URL else [False]):
        for attempt in range(RETRIES):
            try:
                st, _, body = _oz_http_call(
                    OZ_BASE + "/api/login?" + login_qs,
                    method="POST", data_obj=payload, headers=hdrs_post, use_proxy=use_px, timeout=20,
                )
                if st in (429, 502, 503, 504) and attempt < RETRIES - 1:
                    time.sleep(min(2 ** attempt, 10))
                    continue
                try:
                    d = json.loads(body) if body else {}
                except Exception:
                    d = {}
                if st == 200 and isinstance(d, dict) and d.get("status") == "ok" and d.get("data"):
                    return 200, str(d["data"]), ""
                msg = (d.get("msg") if isinstance(d, dict) else "") or body[:120]
                return st or 401, "", ("0z_login: " + str(msg))[:140]
            except Exception as e:
                last = (0, "", ("0z_login_err: " + str(e))[:140])
                if attempt < RETRIES - 1:
                    time.sleep(2 ** attempt)
                    continue
        if last[0] == 0:
            continue
        break
    return last


def _login_0z_urllib(op, user, password):
    """直连 urllib opener 模式的 0z OAuth 登录（向 op._cj 写入会话 Cookie）。"""
    cj = getattr(op, "_cj", None)
    if cj is None:
        for h in getattr(op, "handlers", []):
            if isinstance(h, urllib.request.HTTPCookieProcessor):
                cj = h.cookiejar
                break
    handlers = [_NoRedirect()]
    if cj is not None:
        handlers.insert(0, urllib.request.HTTPCookieProcessor(cj))
    px = parse_proxy(PROXY_URL)
    if px and px["scheme"] in ("http", "https"):
        handlers.append(urllib.request.ProxyHandler({"http": PROXY_URL, "https": PROXY_URL}))
    nr_op = urllib.request.build_opener(*handlers)

    req1 = urllib.request.Request(
        BASE + "/api/auth/0z/start",
        headers={"User-Agent": UA["User-Agent"], "Accept": "text/html,application/json,*/*", "Referer": BASE + "/"},
        method="GET",
    )
    try:
        with nr_op.open(req1, timeout=20) as r:
            st1, hdrs1, body1 = r.status, r.headers, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        st1, hdrs1, body1 = e.code, e.headers, e.read().decode("utf-8", "replace")
    if st1 not in (301, 302, 303, 307, 308):
        return st1, ("0z_start_http_%d: %s" % (st1, body1[:100]))
    loc1 = urllib.parse.urljoin(BASE, hdrs1.get("Location", ""))
    login_qs, redir_uri, state = _parse_0z_authorize_url(loc1)
    if not redir_uri or not state:
        return 400, "0z_start_bad_redirect: " + loc1[:100]

    st2, code, detail2 = _casdoor_login_code(login_qs, loc1, user, password, UA["User-Agent"])
    if not code:
        return st2, detail2

    sep = "&" if "?" in redir_uri else "?"
    cb_url = redir_uri + sep + urllib.parse.urlencode({"code": code, "state": state})
    req3 = urllib.request.Request(
        cb_url,
        headers={"User-Agent": UA["User-Agent"], "Accept": "text/html,application/json,*/*", "Referer": OZ_BASE + "/"},
        method="GET",
    )
    try:
        with nr_op.open(req3, timeout=20) as r:
            st3, hdrs3, body3 = r.status, r.headers, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        st3, hdrs3, body3 = e.code, e.headers, e.read().decode("utf-8", "replace")
    if st3 not in (200, 301, 302, 303, 307, 308):
        return st3, ("0z_cb_http_%d: %s" % (st3, body3[:100]))
    return 200, "ok"


def _request(op, req, timeout=20):
    """统一 HTTP 请求：429/503 按 Retry-After 退避重试；其余状态码回 (code, body)。"""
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


def _headers(cookie=None, with_json=True):
    h = dict(UA)
    if not with_json:
        h.pop("Content-Type", None)
    if cookie:
        h["Cookie"] = cookie
    return h


def get(op, path, timeout=20, cookie=None):
    if isinstance(op, _BrowserClient):
        return op.request("GET", path)
    return _request(op, urllib.request.Request(BASE + path, headers=_headers(cookie)), timeout)


def post(op, path, obj=None, timeout=20, cookie=None):
    """obj=None -> 无 body 的 POST；obj 为 dict 则发 JSON。"""
    if isinstance(op, _BrowserClient):
        return op.request("POST", path, obj)
    if obj is None:
        req = urllib.request.Request(BASE + path, headers=_headers(cookie, False), method="POST")
    else:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(BASE + path, data=data, headers=_headers(cookie), method="POST")
    return _request(op, req, timeout)


def is_cf_challenge(status, body):
    """CF Managed Challenge 页面，或站点自身 WAF 风控 JSON（同一出口 IP 被判定异常）。"""
    if status not in (403, 503):
        return False
    b = body or ""
    return ("Just a moment" in b or "challenge-platform" in b or "__cf_chl" in b
            or "请稍候" in b or "异常调用行为" in b)


class _Socks5HttpBridge:
    """极简本地 HTTP CONNECT -> SOCKS5(含账号密码认证) 转发器，解决 Chromium 不支持带认证 SOCKS5 代理的问题。"""

    def __init__(self, px):
        self.px = px
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(32)
        self.port = self.srv.getsockname()[1]
        self._stop = False
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def close(self):
        self._stop = True
        try:
            self.srv.close()
        except Exception:
            pass

    def _accept_loop(self):
        while not self._stop:
            try:
                cli, _ = self.srv.accept()
            except Exception:
                break
            threading.Thread(target=self._handle, args=(cli,), daemon=True).start()

    def _socks5_connect(self, target_host, target_port):
        s = socket.create_connection((self.px["host"], self.px["port"]), timeout=15)
        has_auth = self.px["user"] is not None
        methods = b"\x02\x00" if has_auth else b"\x00"
        s.sendall(bytes([5, len(methods)]) + methods)
        rep = s.recv(2)
        if len(rep) < 2 or rep[0] != 5:
            raise RuntimeError("bad socks5 greeting")
        if rep[1] == 2:
            u = (self.px["user"] or "").encode("utf-8")
            p = (self.px["pass"] or "").encode("utf-8")
            s.sendall(bytes([1, len(u)]) + u + bytes([len(p)]) + p)
            auth_rep = s.recv(2)
            if len(auth_rep) < 2 or auth_rep[1] != 0:
                raise RuntimeError("socks5 auth failed")
        elif rep[1] != 0:
            raise RuntimeError("socks5 method rejected")
        hb = target_host.encode("ascii")
        s.sendall(b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb + struct.pack("!H", target_port))
        r = s.recv(4)
        if len(r) < 4 or r[1] != 0:
            raise RuntimeError("socks5 connect failed")
        atyp = r[3]
        if atyp == 1:
            s.recv(4 + 2)
        elif atyp == 3:
            ln = s.recv(1)[0]
            s.recv(ln + 2)
        elif atyp == 4:
            s.recv(16 + 2)
        return s

    def _handle(self, cli):
        remote = None
        try:
            buf = b""
            while b"\r\n\r\n" not in buf and len(buf) < 8192:
                chunk = cli.recv(4096)
                if not chunk:
                    return
                buf += chunk
            head, rest = buf.split(b"\r\n\r\n", 1)
            first = head.split(b"\r\n", 1)[0].decode("latin1")
            parts = first.split()
            if len(parts) < 2:
                return
            method, target = parts[0].upper(), parts[1]
            if method == "CONNECT":
                host, _, p = target.rpartition(":")
                remote = self._socks5_connect(host, int(p))
                cli.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                if rest:
                    remote.sendall(rest)
            else:
                u = urllib.parse.urlparse(target)
                host = u.hostname
                port = u.port or (443 if u.scheme == "https" else 80)
                remote = self._socks5_connect(host, port)
                path = u.path or "/"
                if u.query:
                    path += "?" + u.query
                lines = head.split(b"\r\n")[1:]
                out_lines = [("%s %s HTTP/1.1" % (method, path)).encode("latin1")]
                for ln in lines:
                    if not ln.lower().startswith(b"proxy-"):
                        out_lines.append(ln)
                remote.sendall(b"\r\n".join(out_lines) + b"\r\n\r\n" + rest)
            while not self._stop:
                rlist, _, _ = select.select([cli, remote], [], [], 30)
                if not rlist:
                    break
                for src in rlist:
                    dst = remote if src is cli else cli
                    data = src.recv(65536)
                    if not data:
                        return
                    dst.sendall(data)
        except Exception:
            try:
                cli.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            except Exception:
                pass
        finally:
            for s in (cli, remote):
                if s:
                    try:
                        s.close()
                    except Exception:
                        pass


class _BrowserClient:
    """用隐身真实浏览器（Linux 优先 Camoufox，其余/兜底用 patchright/playwright Chrome）过 Cloudflare Managed Challenge，
    并在同源页面上下文内执行 fetch，保证 TLS 指纹与 cf_clearance 完全一致。"""

    def __init__(self):
        self._cm = None
        self._p = None
        self._browser = None
        self._ctx = None
        self._page = None
        self._bridge = None
        self._cf_cookies = []
        self._nd_loop = None
        self._nd_browser = None
        self._nd_tab = None
        self._fs_ua = None
        self._fs_cookie_str = ""
        self._fs_session_cookies = ""
        self._fs_jar = {}   # FlareSolverr 模式下保存登录/会话 Cookie（name -> value）
        self.diag = {"engine": None, "titles": [], "cf_at": None, "final": None}

    def _import_sync_playwright(self):
        try:
            from patchright.sync_api import sync_playwright
            return sync_playwright, True
        except ImportError:
            from playwright.sync_api import sync_playwright
            return sync_playwright, False

    def _launch_camoufox(self, pw_proxy):
        from camoufox.sync_api import Camoufox
        kw = dict(headless=False, geoip=True, humanize=True)
        if pw_proxy:
            kw["proxy"] = pw_proxy
        self._cm = Camoufox(**kw)
        obj = self._cm.__enter__()
        self.diag["engine"] = "camoufox"
        self._page = obj.new_page()
        self._ctx = self._page.context
        self._browser = obj if hasattr(obj, "new_context") else None

    def _launch_chromium(self, pw_proxy):
        sync_playwright, is_patchright = self._import_sync_playwright()
        args = [
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled",
            "--use-gl=angle",
            "--use-angle=swiftshader",
            "--enable-webgl",
            "--enable-unsafe-swiftshader",
            "--ignore-gpu-blocklist",
        ]
        if sys.platform == "win32":
            args.append("--window-position=-32000,-32000")

        self._cm = sync_playwright()
        self._p = self._cm.__enter__()

        launch_kw = dict(headless=False, args=args)
        if pw_proxy:
            launch_kw["proxy"] = pw_proxy

        chrome_win = r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
        chrome_win64 = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        if sys.platform == "win32" and os.path.exists(chrome_win):
            launch_kw["executable_path"] = chrome_win
        elif sys.platform == "win32" and os.path.exists(chrome_win64):
            launch_kw["executable_path"] = chrome_win64
        else:
            launch_kw["channel"] = "chrome"

        self._browser = self._p.chromium.launch(**launch_kw)
        self._ctx = self._browser.new_context(locale="zh-CN", timezone_id="Asia/Shanghai")
        self.diag["engine"] = "patchright" if is_patchright else "playwright-chrome"
        if not is_patchright:
            self._ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        self._page = self._ctx.new_page()

    def _teardown_engine(self):
        """切换引擎前：关掉上一个引擎的浏览器句柄并清空其状态（保留 socks5 桥）。"""
        if self._nd_browser is not None:
            try:
                self._nd_browser.stop()
            except Exception:
                pass
            try:
                if self._nd_loop and not self._nd_loop.is_closed():
                    self._nd_loop.close()
            except Exception:
                pass
        try:
            if self._browser:
                self._browser.close()
        except Exception:
            pass
        try:
            if self._cm:
                self._cm.__exit__(None, None, None)
        except Exception:
            pass
        self._cm = None
        self._p = None
        self._browser = None
        self._ctx = None
        self._page = None
        self._nd_loop = None
        self._nd_browser = None
        self._nd_tab = None
        self._fs_ua = None
        self._fs_cookie_str = ""
        self._fs_session_cookies = ""
        self._fs_jar = {}
        self._cf_cookies = []
        tried = self.diag.get("tried")
        self.diag.clear()
        self.diag.update({"engine": None, "titles": [], "cf_at": None, "final": None})
        if tried:
            self.diag["tried"] = tried

    def _snapshot_attempt(self, result):
        self.diag["result"] = result
        tried = self.diag.get("tried") or []
        tried.append({k: v for k, v in self.diag.items() if k != "tried"})
        self.diag["tried"] = tried

    def _wait_cf(self, wait_sec):
        try:
            self._page.goto(BASE + "/", wait_until="load", timeout=60000)
        except Exception as e:
            self.diag["goto_err"] = str(e)[:120]
        t0 = time.time()
        deadline = t0 + wait_sec
        last_click = 0.0
        last_probe = 0
        reloaded = False
        while time.time() < deadline:
            self._page.wait_for_timeout(1500)
            try:
                title = self._page.title()
            except Exception:
                title = ""
            try:
                url = self._page.url
            except Exception:
                url = ""
            if time.time() - last_probe >= 10:
                last_probe = time.time()
                self.diag["titles"].append([round(time.time() - t0, 1), (title or "")[:40], (url or "")[:60]])
            try:
                cookies = self._ctx.cookies()
            except Exception:
                cookies = []
            cf = [c for c in cookies if c.get("name") == "cf_clearance"]
            if cf and self.diag["cf_at"] is None:
                self.diag["cf_at"] = round(time.time() - t0, 1)
                self.diag["titles"].append([self.diag["cf_at"], (title or "")[:40]])
            low = (title or "").lower()
            still_cf = (
                not title
                or "just a moment" in low
                or "请稍候" in title
                or "잠시만" in title
                or low.startswith("loading ")
                or "attention required" in low
            )
            if cf and still_cf and not reloaded and (time.time() - t0) >= (self.diag["cf_at"] + 8.0):
                reloaded = True
                self.diag["reloaded_at"] = round(time.time() - t0, 1)
                try:
                    self._page.goto(BASE + "/", wait_until="domcontentloaded", timeout=20000)
                except Exception as e:
                    self.diag["reload_err"] = str(e)[:80]
            if cf and not still_cf:
                # 页面已过挑战：连续探测，fetch 可能因 document 仍在替换而失败一次
                for _ in range(3):
                    try:
                        st, _ = self._raw_fetch("GET", "/api/public/announcements")
                    except Exception:
                        st = 0
                    if st == 200:
                        self._cf_cookies = [c for c in self._ctx.cookies() if c.get("name", "").startswith("cf_")]
                        self.diag["final"] = "ok@%.1fs" % (time.time() - t0)
                        return True
                    self._page.wait_for_timeout(1200)
            if not cf and (time.time() - t0) >= 4.0 and (time.time() - last_click) >= 6.0:
                for fr in self._page.frames:
                    if "challenges.cloudflare.com" in (fr.url or ""):
                        try:
                            box = fr.frame_element().bounding_box()
                            if box and box["width"] > 0 and box["height"] > 0:
                                self._page.mouse.click(box["x"] + 28, box["y"] + box["height"] / 2)
                                last_click = time.time()
                                break
                        except Exception:
                            pass
        # 再做一次实际 fetch 探测，以防站点不需要 cf_clearance 或 title 刚完成跳转
        try:
            st, _ = self._raw_fetch("GET", "/api/public/announcements")
            self._cf_cookies = [c for c in self._ctx.cookies() if c.get("name", "").startswith("cf_")]
            self.diag["final"] = "last-probe-%d@%.1fs" % (st, time.time() - t0)
            return st == 200
        except Exception as e:
            self.diag["final"] = "probe-err %s" % str(e)[:60]
            return False

    def start(self, wait_sec=90):
        px = parse_proxy(PROXY_URL)
        pw_proxy = None
        if px:
            if px["scheme"] in ("socks5", "socks5h") and px["user"] is not None:
                self._bridge = _Socks5HttpBridge(px)
                pw_proxy = {"server": "http://127.0.0.1:%d" % self._bridge.port}
            else:
                pw_proxy = {"server": "%s://%s:%d" % (px["scheme"], px["host"], px["port"])}
                if px["user"] is not None:
                    pw_proxy["username"] = px["user"]
                    pw_proxy["password"] = px["pass"] or ""

        want = BROWSER_ENGINE
        engines = [want]
        if sys.platform != "win32":
            # 主引擎失败时按序兜底：chrome（patchright + 真实 Chrome，可点 Turnstile）→ camoufox
            for e in ("chrome", "camoufox"):
                if e not in engines:
                    engines.append(e)
        last_exc = None
        for eng in engines:
            self._teardown_engine()
            try:
                if eng == "flaresolverr":
                    if self._start_flaresolverr(wait_sec):
                        return True
                elif eng == "nodriver":
                    if self._start_nodriver(pw_proxy, wait_sec):
                        return True
                else:
                    if eng in ("auto", "camoufox") and sys.platform != "win32":
                        try:
                            self._launch_camoufox(pw_proxy)
                        except ImportError:
                            if want == "camoufox":
                                raise
                            continue
                    else:
                        self._launch_chromium(pw_proxy)
                    if self._wait_cf(wait_sec):
                        return True
                self._snapshot_attempt("failed")
            except Exception as e:
                last_exc = e
                self._snapshot_attempt("error: " + str(e)[:100])
        if last_exc is not None:
            raise last_exc
        return False

    def _start_flaresolverr(self, wait_sec):
        self.diag["engine"] = "flaresolverr"
        fs_url = os.environ.get("FLARESOLVERR_URL", "http://127.0.0.1:8191/v1")
        payload = {
            "cmd": "request.get",
            "url": BASE + "/api/public/announcements",
            "maxTimeout": int(wait_sec * 1000),
        }
        if PROXY_URL:
            payload["proxy"] = {"url": PROXY_URL}
        req = urllib.request.Request(
            fs_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        res = None
        for attempt in range(3):
            try:
                with opener.open(req, timeout=wait_sec + 15) as r:
                    res = json.loads(r.read().decode("utf-8", "replace"))
                break
            except urllib.error.HTTPError as e:
                err_body = ""
                try:
                    err_body = e.read().decode("utf-8", "replace")[:120]
                except Exception:
                    pass
                self.diag["fs_http_err"] = "%s: %s" % (e.code, err_body)
                if attempt == 2:
                    raise
                time.sleep(5)
            except Exception as e:
                if attempt == 2:
                    raise
                time.sleep(5)
        sol = res.get("solution") or {}
        self.diag["fs_status"] = res.get("status")
        self.diag["sol_status"] = sol.get("status")
        self.diag["fs_msg"] = str(res.get("message") or "")[:120]
        cookies = sol.get("cookies") or []
        cf = [c for c in cookies if c.get("name") == "cf_clearance"]
        self._cf_cookies = cf
        self._fs_ua = sol.get("userAgent") or UA
        self._fs_cookie_str = "; ".join("%s=%s" % (c["name"], c["value"]) for c in cookies if c.get("name"))
        self.diag["final"] = "fs-%s@sol=%s" % (res.get("status"), sol.get("status"))
        return sol.get("status") == 200

    def _start_nodriver(self, pw_proxy, wait_sec):
        import asyncio
        import nodriver as uc

        self._nd_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._nd_loop)
        args = [
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--use-gl=angle",
            "--use-angle=swiftshader",
            "--enable-webgl",
            "--enable-unsafe-swiftshader",
            "--ignore-gpu-blocklist",
            "--lang=zh-CN",
        ]
        if pw_proxy and pw_proxy.get("server"):
            args.append("--proxy-server=" + pw_proxy["server"])

        async def _boot():
            import shutil
            exe = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
            kw = dict(headless=False, sandbox=False, browser_args=args)
            if exe:
                kw["browser_executable_path"] = exe
            self._nd_browser = await uc.start(**kw)
            self.diag["engine"] = "nodriver"
            self._nd_tab = await self._nd_browser.get(BASE + "/")
            t0 = time.time()
            deadline = t0 + wait_sec
            last_probe = 0.0
            while time.time() < deadline:
                await asyncio.sleep(1.5)
                try:
                    title = await self._nd_tab.evaluate("document.title")
                except Exception:
                    title = ""
                try:
                    url = await self._nd_tab.evaluate("location.href")
                except Exception:
                    url = ""
                if time.time() - last_probe >= 10:
                    last_probe = time.time()
                    self.diag["titles"].append([round(time.time() - t0, 1), str(title or "")[:40], str(url or "")[:60]])
                try:
                    cookies = await self._nd_browser.cookies.get_all()
                except Exception:
                    cookies = []
                cf = [c for c in cookies if getattr(c, "name", "") == "cf_clearance"]
                if cf and self.diag["cf_at"] is None:
                    self.diag["cf_at"] = round(time.time() - t0, 1)
                    self.diag["titles"].append([self.diag["cf_at"], str(title or "")[:40]])
                low = str(title or "").lower()
                still_cf = (
                    not title
                    or "just a moment" in low
                    or "请稍候" in str(title)
                    or "잠시만" in str(title)
                    or low.startswith("loading ")
                    or "attention required" in low
                )
                if cf and not still_cf:
                    for _ in range(3):
                        st, _ = await self._nd_fetch("GET", "/api/public/announcements")
                        if st == 200:
                            self._cf_cookies = [c for c in await self._nd_browser.cookies.get_all() if getattr(c, "name", "").startswith("cf_")]
                            self.diag["final"] = "ok@%.1fs" % (time.time() - t0)
                            return True
                        await asyncio.sleep(1.2)
            st, _ = await self._nd_fetch("GET", "/api/public/announcements")
            self._cf_cookies = [c for c in await self._nd_browser.cookies.get_all() if getattr(c, "name", "").startswith("cf_")]
            self.diag["final"] = "last-probe-%d@%.1fs" % (st, time.time() - t0)
            return st == 200

        return self._nd_loop.run_until_complete(_boot())

    async def _nd_fetch(self, method, path, obj=None):
        payload = json.dumps(obj, ensure_ascii=False) if obj is not None else None
        js = """(async () => {
            const opts = {method: %s, credentials: 'same-origin'};
            const payload = %s;
            if (payload !== null) {
                opts.headers = {'Content-Type': 'application/json'};
                opts.body = payload;
            }
            const r = await fetch(%s, opts);
            const text = await r.text();
            return JSON.stringify({status: r.status, text});
        })()""" % (json.dumps(method), json.dumps(payload), json.dumps(path))
        raw = await self._nd_tab.evaluate(js, await_promise=True)
        res = json.loads(raw) if isinstance(raw, str) else raw
        return int(res["status"]), res["text"]

    def reset_session(self, cookie_header=""):
        """切换账号前清空非 cf_* Cookie，并按需注入 0z 导出的会话 Cookie。"""
        if self._fs_ua is not None:
            self._fs_jar = {}   # 换账号：清掉上一个账号的登录态
            self._fs_session_cookies = cookie_header or ""
            return
        if not self._ctx:
            return
        self._ctx.clear_cookies()
        if self._cf_cookies:
            self._ctx.add_cookies(self._cf_cookies)
        if cookie_header:
            add = []
            for part in cookie_header.split(";"):
                part = part.strip()
                if "=" not in part:
                    continue
                k, v = part.split("=", 1)
                add.append({"name": k.strip(), "value": v.strip(), "url": BASE})
            if add:
                self._ctx.add_cookies(add)

    def _absorb_set_cookie(self, resp):
        """FlareSolverr 模式：从响应头收集 Set-Cookie，供后续请求带上（登录态关键）。"""
        headers = resp.headers if hasattr(resp, "headers") else None
        _absorb_set_cookies_from_headers(headers, self._fs_jar)

    def _fs_cookie_header(self):
        """合并 FlareSolverr 给的 cf cookie、导出 Cookie、以及登录后收到的会话 cookie。
        同名 cookie 以会话 jar 为准（避免旧 session 排在前面被服务端先读到）。"""
        jar = {}
        jar.update(_cookie_str_to_dict(self._fs_cookie_str))
        jar.update(_cookie_str_to_dict(self._fs_session_cookies))
        jar.update(self._fs_jar)
        return _dict_to_cookie_str(jar)

    def _login_0z_fs(self, user, password):
        """FlareSolverr 模式下的 0z OAuth 登录：沿用 cf_clearance 与 UA 完成 start -> auth.0z.hk -> callback。"""
        for cf_try in range(2):
            site_jar = _cookie_str_to_dict(self._fs_cookie_str)
            ua_str = self._fs_ua or UA["User-Agent"]
            st1, hdrs1, body1 = 0, None, ""
            for attempt in range(RETRIES):
                try:
                    st1, hdrs1, body1 = _oz_http_call(
                        BASE + "/api/auth/0z/start",
                        method="GET",
                        headers={
                            "User-Agent": ua_str,
                            "Accept": "text/html,application/xhtml+xml,application/json,*/*",
                            "Referer": BASE + "/",
                            "Cookie": _dict_to_cookie_str(site_jar),
                        },
                        use_proxy=bool(PROXY_URL),
                        no_redirect=True,
                        timeout=25,
                    )
                    if st1 in (429, 500, 502, 503, 504) and attempt < RETRIES - 1:
                        time.sleep(min(2 ** attempt, 15))
                        continue
                    break
                except Exception as e:
                    body1 = str(e)[:120]
                    if attempt < RETRIES - 1:
                        time.sleep(2 ** attempt)
                        continue
                    return 0, ("0z_start_err: " + body1)[:140]

            if st1 == 403 and cf_try == 0:
                try:
                    self._start_flaresolverr(90)
                except Exception:
                    pass
                continue
            if st1 not in (301, 302, 303, 307, 308):
                return st1, ("0z_start_http_%d: %s" % (st1, (body1 or "")[:100]))
            _absorb_set_cookies_from_headers(hdrs1, site_jar)
            loc1 = urllib.parse.urljoin(BASE, (hdrs1.get("Location") if hdrs1 else "") or "")
            login_qs, redir_uri, state = _parse_0z_authorize_url(loc1)
            if not redir_uri or not state:
                return 400, "0z_start_bad_redirect: " + loc1[:100]

            st2, code, detail2 = _casdoor_login_code(login_qs, loc1, user, password, ua_str)
            if not code:
                return st2, detail2

            sep = "&" if "?" in redir_uri else "?"
            cb_url = redir_uri + sep + urllib.parse.urlencode({"code": code, "state": state})
            st3, hdrs3, body3 = 0, None, ""
            for attempt in range(RETRIES):
                try:
                    st3, hdrs3, body3 = _oz_http_call(
                        cb_url,
                        method="GET",
                        headers={
                            "User-Agent": ua_str,
                            "Accept": "text/html,application/xhtml+xml,application/json,*/*",
                            "Referer": OZ_BASE + "/",
                            "Cookie": _dict_to_cookie_str(site_jar),
                        },
                        use_proxy=bool(PROXY_URL),
                        no_redirect=True,
                        timeout=25,
                    )
                    if st3 in (429, 500, 502, 503, 504) and attempt < RETRIES - 1:
                        time.sleep(min(2 ** attempt, 15))
                        continue
                    break
                except Exception as e:
                    body3 = str(e)[:120]
                    if attempt < RETRIES - 1:
                        time.sleep(2 ** attempt)
                        continue
                    return 0, ("0z_cb_err: " + body3)[:140]

            if st3 not in (200, 301, 302, 303, 307, 308):
                return st3, ("0z_cb_http_%d: %s" % (st3, (body3 or "")[:100]))
            _absorb_set_cookies_from_headers(hdrs3, site_jar)
            site_jar.pop("77625_0z_state", None)
            base_cf = _cookie_str_to_dict(self._fs_cookie_str)
            added = {k: v for k, v in site_jar.items() if k not in base_cf or base_cf[k] != v}
            if not added:
                return 401, "0z_cb_no_session_cookie"
            self._fs_jar.update(added)
            return 200, "ok"
        return 403, "0z_cf_retry_exhausted"

    def _login_0z_page(self, user, password):
        """Playwright / Patchright / Camoufox 浏览器页面模式下的 0z OAuth 登录。"""
        try:
            self._page.goto(BASE + "/api/auth/0z/start", wait_until="domcontentloaded", timeout=30000)
            deadline = time.time() + 15
            while time.time() < deadline:
                cur = self._page.url or ""
                if cur.startswith(OZ_BASE):
                    break
                self._page.wait_for_timeout(500)
            loc1 = self._page.url or ""
            if not loc1.startswith(OZ_BASE):
                return 0, ("0z_start_unexpected_url: " + loc1[:120])
            login_qs, redir_uri, state = _parse_0z_authorize_url(loc1)
            if not redir_uri or not state:
                return 400, "0z_start_bad_redirect: " + loc1[:100]
            res = self._page.evaluate(
                """async ([loginQs, user, password, defApp, defOrg]) => {
                    let appName = defApp, orgName = defOrg;
                    try {
                        const r0 = await fetch('/api/get-app-login?' + loginQs, {credentials: 'include'});
                        if (r0.ok) {
                            const d0 = await r0.json();
                            if (d0 && d0.data) {
                                appName = d0.data.name || appName;
                                orgName = d0.data.organization || orgName;
                            }
                        }
                    } catch (_) {}
                    const r = await fetch('/api/login?' + loginQs, {
                        method: 'POST',
                        credentials: 'include',
                        headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({
                            application: appName,
                            organization: orgName,
                            username: user,
                            password: password,
                            autoSignin: true,
                            type: 'code',
                            signinMethod: 'Password',
                        }),
                    });
                    return {status: r.status, text: await r.text()};
                }""",
                [login_qs, user, password, OZ_APP, OZ_ORG],
            )
            st2 = int(res["status"])
            txt2 = res["text"] or ""
            try:
                d2 = json.loads(txt2) if txt2 else {}
            except Exception:
                d2 = {}
            if st2 != 200 or d2.get("status") != "ok" or not d2.get("data"):
                msg = (d2.get("msg") if isinstance(d2, dict) else "") or txt2[:120]
                return st2 or 401, ("0z_login: " + str(msg))[:140]
            sep = "&" if "?" in redir_uri else "?"
            cb_url = redir_uri + sep + urllib.parse.urlencode({"code": str(d2["data"]), "state": state})
            self._page.goto(cb_url, wait_until="domcontentloaded", timeout=30000)
            wait_end = time.time() + 15
            while time.time() < wait_end:
                try:
                    t = (self._page.title() or "").lower()
                except Exception:
                    t = ""
                if (self._page.url or "").startswith(BASE) and not (
                    not t or "just a moment" in t or "请稍候" in t or "attention required" in t
                ):
                    break
                self._page.wait_for_timeout(800)
            try:
                self._cf_cookies = [c for c in self._ctx.cookies() if c.get("name", "").startswith("cf_")]
            except Exception:
                pass
            return 200, "ok"
        except Exception as e:
            return 0, ("0z_page_err: " + str(e))[:140]
        finally:
            try:
                if not (self._page.url or "").startswith(BASE):
                    self._page.goto(BASE + "/", wait_until="domcontentloaded", timeout=20000)
            except Exception:
                pass

    def login_0z(self, user, password):
        if self._fs_ua is not None:
            return self._login_0z_fs(user, password)
        if self._page is not None:
            return self._login_0z_page(user, password)
        if self._nd_browser is not None:
            return 0, "0z_nodriver_unsupported"
        return 0, "0z_no_browser_ctx"

    def _raw_fetch(self, method, path, obj=None):
        if self._fs_ua is not None:
            ck = self._fs_cookie_header()
            hdrs = {"User-Agent": self._fs_ua, "Accept": "application/json, text/plain, */*"}
            if ck:
                hdrs["Cookie"] = ck
            data = None
            if obj is not None:
                data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                hdrs["Content-Type"] = "application/json"
            req = urllib.request.Request(BASE + path, data=data, headers=hdrs, method=method)
            ph = urllib.request.ProxyHandler({"http": PROXY_URL, "https": PROXY_URL}) if PROXY_URL else urllib.request.ProxyHandler({})
            op = urllib.request.build_opener(ph)
            try:
                with op.open(req, timeout=25) as r:
                    self._absorb_set_cookie(r)
                    return r.status, r.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                self._absorb_set_cookie(e)
                return e.code, e.read().decode("utf-8", "replace")
        if self._nd_browser is not None:
            return self._nd_loop.run_until_complete(self._nd_fetch(method, path, obj))
        payload = json.dumps(obj, ensure_ascii=False) if obj is not None else None
        res = self._page.evaluate(
            """async ([method, path, payload]) => {
                const opts = {method, credentials: 'same-origin'};
                if (payload !== null) {
                    opts.headers = {'Content-Type': 'application/json'};
                    opts.body = payload;
                }
                const r = await fetch(path, opts);
                const text = await r.text();
                return {status: r.status, text};
            }""",
            [method, path, payload],
        )
        return int(res["status"]), res["text"]

    def request(self, method, path, obj=None):
        last = (0, "")
        for i in range(RETRIES):
            try:
                st, body = self._raw_fetch(method, path, obj)
                last = (st, body)
                if st in (429, 500, 502, 503, 504) and i < RETRIES - 1:
                    time.sleep(min(2 ** i, 30))
                    continue
                if st == 403 and self._fs_ua is not None and i < RETRIES - 1:
                    # cf_clearance 绑定出口 IP，代理换节点后会失效：重新过盾再试
                    try:
                        self._start_flaresolverr(90)
                    except Exception:
                        pass
                    time.sleep(2 ** i)
                    continue
                return st, body
            except Exception as e:
                last = (0, str(e)[:160])
                if i < RETRIES - 1:
                    time.sleep(2 ** i)
                    continue
                return last
        return last

    def close(self):
        if self._nd_browser is not None:
            try:
                self._nd_browser.stop()
            except Exception:
                pass
            try:
                if self._nd_loop and not self._nd_loop.is_closed():
                    self._nd_loop.close()
            except Exception:
                pass
        try:
            if self._browser:
                self._browser.close()
        except Exception:
            pass
        try:
            if self._cm:
                self._cm.__exit__(None, None, None)
        except Exception:
            pass
        if self._bridge:
            self._bridge.close()


def _should_try_browser():
    if FORCE_BROWSER or PROXY_URL:
        return True
    # GitHub Actions 无 PROXY_URL 时，已实测 Azure 机房 IP 无法通过 CF Managed Challenge
    if os.environ.get("GITHUB_ACTIONS", "").lower() == "true":
        return False
    return True


def do_checkin(op, cookie=None):
    """签到窗口内调用；返回状态字典，任何异常都吞掉不影响兑换。"""
    try:
        st, me_body = get(op, "/api/auth/me", cookie=cookie)
        if st != 200:
            return {"attempted": False, "reason": "me_http_%d" % st, "body": me_body[:80]}
        if "未登录" in me_body:
            return {"attempted": False, "reason": "not_logged_in"}
        me = json.loads(me_body)
        if me.get("checkin_enabled", True) is False:
            return {"attempted": False, "reason": "disabled"}
        if me.get("checked_in_today", False):
            return {"attempted": False, "reason": "already"}
        st, rb = post(op, "/api/account/checkin", cookie=cookie)
        d = json.loads(rb) if rb else {}
        if st == 400 and ("已签" in rb or "重复" in rb or "checked" in rb.lower()):
            return {"attempted": True, "ok": True, "reason": "already_server"}
        return {"attempted": True, "ok": st == 200,
                "points": d.get("points"), "credits": d.get("credits")}
    except Exception as e:
        return {"attempted": True, "ok": False, "error": str(e)[:160]}


def run_account(acct, targets, win, browser_client=None):
    """单账号完整流程：登录 -> 验活 -> 签到 -> 逐码兑换。异常不冒泡。"""
    label = acct["label"]
    out = {"label": label, "login": False, "checkin": None, "redeemed": []}
    try:
        ck = acct.get("cookie", "")
        auth_pref = (acct.get("auth") or "auto").lower()
        if auth_pref not in ("auto", "password", "0z"):
            auth_pref = "auto"
        if browser_client is not None:
            op = browser_client
            browser_client.reset_session(ck)
        else:
            op = opener()

        def _login_pw():
            st_l, body_l = post(op, "/api/auth/login",
                                {"username": acct["user"], "password": acct["pass"], "remember": True},
                                cookie=ck)
            out["login_http"] = st_l
            if st_l != 200:
                out["login_body"] = body_l[:120]
            return st_l, body_l

        def _login_0z():
            if browser_client is not None:
                st_l, body_l = browser_client.login_0z(acct["user"], acct["pass"])
            else:
                st_l, body_l = _login_0z_urllib(op, acct["user"], acct["pass"])
            out["login_http"] = st_l
            if st_l != 200:
                out["login_body"] = body_l[:120]
            else:
                out.pop("login_body", None)
            return st_l, body_l

        resolved_auth = "cookie" if ck else ("0z" if auth_pref == "0z" else "password")
        if ck:
            out["auth"] = "cookie"
            st, me = get(op, "/api/auth/me", cookie=ck)
            if (st != 200 or "未登录" in me) and acct.get("pass"):
                # Cookie 失效但同时配了密码时自动重登续期
                ck = ""
                if browser_client is not None:
                    browser_client.reset_session("")
        else:
            st = 0
            me = ""

        if not ck:
            if auth_pref == "0z":
                resolved_auth = "0z"
                out["auth"] = "0z"
                _login_0z()
            elif auth_pref == "password":
                resolved_auth = "password"
                out["auth"] = "password"
                _login_pw()
            else:
                resolved_auth = "password"
                out["auth"] = "password"
                st_l, body_l = _login_pw()
                if st_l in (400, 401, 403) and not is_cf_challenge(st_l, body_l):
                    resolved_auth = "0z"
                    out["auth"] = "0z_auto"
                    _login_0z()
            st, me = get(op, "/api/auth/me", cookie=ck)

        def _relogin():
            return _login_0z() if resolved_auth == "0z" else _login_pw()

        if (st != 200 or "未登录" in me) and not ck:
            # 登录后首次 /me 偶发失败（会话 cookie 未生效/瞬时 5xx）：重登一次再验
            time.sleep(1.5)
            _relogin()
            st, me = get(op, "/api/auth/me", cookie=ck)
        if st != 200 or "未登录" in me:
            out["error"] = ("login failed" if not ck else "cookie invalid or expired") + " (me_http_%d)" % st
            return out
        out["login"] = True

        if win:
            out["checkin"] = do_checkin(op, ck)
            if out["checkin"].get("reason") == "not_logged_in" and not ck:
                # 登录态在签到前丢了：重登一次再签
                time.sleep(1.5)
                _relogin()
                out["checkin"] = do_checkin(op, ck)

        for aid, age, codes in targets:
            for c in codes:
                rec = {"announcement": aid, "code": c[:4] + "...", "full": c, "age_sec": age}
                try:
                    st, rbody = post(op, "/api/account/redeem", {"code": c}, cookie=ck)
                    rec.update({"status": st, "body": rbody[:160]})
                except Exception as e:
                    rec["error"] = str(e)[:160]
                out["redeemed"].append(rec)
    except Exception as e:
        out["error"] = str(e)[:160]
    return out


def main():
    now = int(time.time())
    result = {"now": now, "targets": 0, "accounts": [], "redeemed": [], "checkin": None}

    browser_client = None
    attempt_diag = {}
    try:
        if FORCE_BROWSER:
            browser_client = _BrowserClient()
            browser_client.start()
            st, body = get(browser_client, "/api/public/announcements")
        else:
            pub = opener()
            st, body = get(pub, "/api/public/announcements")
            if is_cf_challenge(st, body) and _should_try_browser():
                bc = None
                try:
                    bc = _BrowserClient()
                    attempt_diag = bc.diag
                    attempt_diag["start_ok"] = bc.start()
                    attempt_diag["cf_cookies"] = len(bc._cf_cookies)
                    st2, body2 = get(bc, "/api/public/announcements")
                    attempt_diag["probe_status"] = st2
                    if st2 == 200:
                        browser_client = bc
                        st, body = st2, body2
                    else:
                        bc.close()
                        st, body = st2, body2
                except Exception as e:
                    attempt_diag["exc"] = str(e)[:120]
                    body = ("browser_fallback_err: " + str(e))[:160]
                    if bc is not None:
                        try:
                            bc.close()
                        except Exception:
                            pass

        win = in_checkin_window(now)
        payload = None
        if st == 200:
            try:
                payload = json.loads(body)
            except Exception:
                payload = None  # 维护期/风控页可能 200 返回 HTML 或空串
        if st != 200 or not isinstance(payload, dict):
            skip_tag = "announcements_unavailable"
            if is_cf_challenge(st, body) and not PROXY_URL and os.environ.get("GITHUB_ACTIONS", "").lower() == "true":
                skip_tag = "announcements_unavailable_cf_needs_proxy"
            if isinstance(body, str) and '"maintenance"' in body and "true" in body.lower():
                skip_tag = "site_maintenance"
            dbg = dict(attempt_diag)
            if browser_client is not None:
                dbg = browser_client.diag
            if win and browser_client is not None:
                # 公告接口抖动时，签到窗口内仍继续登录并尝试签到
                accounts = load_accounts()
                for i, acct in enumerate(accounts):
                    if i:
                        time.sleep(ACCOUNT_GAP)
                    ares = run_account(acct, [], win, browser_client=browser_client)
                    result["accounts"].append(ares)
                    if result["checkin"] is None and ares["checkin"] is not None:
                        result["checkin"] = ares["checkin"]
            detail = body[:160] if isinstance(body, str) else str(body)[:160]
            if st == 200 and payload is None:
                detail = "non-json: " + detail
            result.update({"skipped": skip_tag, "status": st, "detail": detail, "diag": dbg})
            print(json.dumps(result, ensure_ascii=False))
            return

        anns = (payload.get("announcements") or [])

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

        accounts = load_accounts()
        if not accounts:
            raise RuntimeError("no accounts configured (REDEEM_USER / REDEEM_PASS)")

        if browser_client is None and any((a.get("auth") or "").lower() == "0z" for a in accounts):
            # 0z OAuth 的 /api/auth/0z/start 会吃 CF 挑战：先过盾（FlareSolverr / 浏览器），再走 0z 登录
            bc0z = None
            try:
                bc0z = _BrowserClient()
                ok0z = bc0z.start()
                attempt_diag["bc_0z_start"] = ok0z
                if ok0z:
                    browser_client = bc0z
                    bc0z = None
            except Exception as e:
                attempt_diag["bc_0z_err"] = str(e)[:120]
            finally:
                if bc0z is not None:
                    try:
                        bc0z.close()
                    except Exception:
                        pass

        for i, acct in enumerate(accounts):
            if i:
                time.sleep(ACCOUNT_GAP)
            ares = run_account(acct, targets, win, browser_client=browser_client)
            result["accounts"].append(ares)
            result["redeemed"].extend(ares["redeemed"])
            if result["checkin"] is None and ares["checkin"] is not None:
                result["checkin"] = ares["checkin"]

        print(json.dumps(result, ensure_ascii=False))
    finally:
        if browser_client is not None:
            browser_client.close()


if __name__ == "__main__":
    main()
