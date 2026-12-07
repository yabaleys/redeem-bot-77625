#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys, os, json, time, urllib.request
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

px = os.environ.get("PROXY_URL", "")
if px:
    op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": px, "https": px}))
    try:
        with op.open("https://ipinfo.io/json", timeout=10) as r:
            d = json.loads(r.read().decode())
            ip = d.get("ip", "")
            print("PROXY_IPINFO:", {"ip_prefix": ".".join(ip.split(".")[:2]) + ".*.*", "country": d.get("country"), "org": d.get("org")})
    except Exception as e:
        print("PROXY_IPINFO_ERR:", e)

from patchright.sync_api import sync_playwright

def run_test(mode):
    print(f"=== MODE: {mode} ===")
    with sync_playwright() as p:
        args = ["--no-sandbox", "--disable-dev-shm-usage"]
        if mode == "no_blink":
            args.append("--disable-blink-features=AutomationControlled")
        kw = dict(headless=False, channel="chrome", args=args)
        if px:
            kw["proxy"] = {"server": px}
        if mode == "persistent":
            ctx = p.chromium.launch_persistent_context("/tmp/pr_prof", locale="zh-CN", timezone_id="Asia/Shanghai", **kw)
            b = None
        else:
            b = p.chromium.launch(**kw)
            ctx = b.new_context(locale="zh-CN", timezone_id="Asia/Shanghai")
        pg = ctx.new_page()
        pg.goto("https://ly.77625.xyz/", wait_until="domcontentloaded", timeout=45000)
        for i in range(12):
            pg.wait_for_timeout(2000)
            title = pg.title()
            cookies = [c["name"] for c in ctx.cookies()]
            frames = [f.url[:70] for f in pg.frames]
            if i in (0, 2, 5, 8, 11) or "cf_clearance" in cookies:
                print(f"  t={(i+1)*2}s title={title!r} cf={'cf_clearance' in cookies} frames={frames}")
            # Try clicking Turnstile widget if an iframe exists
            if i == 3 and "cf_clearance" not in cookies:
                for fr in pg.frames:
                    if "challenges.cloudflare.com" in fr.url:
                        try:
                            el = fr.frame_element()
                            box = el.bounding_box()
                            print("  cf iframe box:", box)
                            if box and box["width"] > 0:
                                pg.mouse.click(box["x"] + 28, box["y"] + box["height"] / 2)
                                print("  clicked turnstile box")
                        except Exception as e:
                            print("  click err:", e)
            if "cf_clearance" in cookies and "Just a moment" not in title and "请稍候" not in title:
                break
        res = pg.evaluate("""async () => {
            let webgl = "";
            try {
                const c = document.createElement('canvas');
                const gl = c.getContext('webgl');
                const dbg = gl && gl.getExtension('WEBGL_debug_renderer_info');
                webgl = dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : '';
            } catch (e) {}
            const r = await fetch('/api/public/announcements');
            return {status: r.status, len: (await r.text()).length, webgl, ua: navigator.userAgent, wd: navigator.webdriver};
        }""")
        print("  RESULT:", res)
        ctx.close()
        if b:
            b.close()

run_test("persistent")
run_test("no_blink")
