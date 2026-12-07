#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys, os, json, time, urllib.request
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

px = os.environ.get("PROXY_URL", "")
if px:
    op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": px, "https": px}))
    for u in ("https://api.ipify.org", "https://api.ipify.org"):
        try:
            with op.open(u, timeout=10) as r:
                ip = r.read().decode().strip()
                print("PROXY_IPIFY:", ".".join(ip.split(".")[:2]) + ".*.*")
        except Exception as e:
            print("PROXY_IPIFY_ERR:", e)

from patchright.sync_api import sync_playwright

def run_test(mode):
    print(f"=== MODE: {mode} ===")
    with sync_playwright() as p:
        args = [
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--use-gl=angle",
            "--use-angle=swiftshader",
            "--enable-webgl",
            "--enable-unsafe-swiftshader",
            "--ignore-gpu-blocklist",
        ]
        kw = dict(headless=False, channel="chrome", args=args)
        if px:
            kw["proxy"] = {"server": px}
        if mode == "persistent":
            ctx = p.chromium.launch_persistent_context("/tmp/pr_prof2", locale="zh-CN", timezone_id="Asia/Shanghai", **kw)
            b = None
        else:
            b = p.chromium.launch(**kw)
            ctx = b.new_context(locale="zh-CN", timezone_id="Asia/Shanghai")
        pg = ctx.new_page()
        pg.goto("https://ly.77625.xyz/", wait_until="domcontentloaded", timeout=45000)
        clicked = False
        for i in range(15):
            pg.wait_for_timeout(2000)
            try:
                title = pg.title()
            except Exception:
                title = "<nav>"
            cookies = {c["name"]: c["value"] for c in ctx.cookies()}
            has_cf = "cf_clearance" in cookies
            frames = [f.url[:65] for f in pg.frames]
            if i in (0, 2, 4, 7, 10, 14) or (has_cf and "Just a moment" not in title and "请稍候" not in title):
                print(f"  t={(i+1)*2}s title={title!r} cf={has_cf} frames={frames}")
            if not clicked and not has_cf:
                for fr in pg.frames:
                    if "challenges.cloudflare.com" in fr.url:
                        try:
                            box = fr.frame_element().bounding_box()
                            if box and box["width"] > 0 and box["height"] > 0:
                                pg.mouse.click(box["x"] + 28, box["y"] + box["height"] / 2)
                                clicked = True
                                print("  clicked turnstile at", box)
                                break
                        except Exception as e:
                            print("  click err:", e)
            if has_cf and title not in ("", "Just a moment...", "请稍候…", "<nav>"):
                break
        res = pg.evaluate("""async () => {
            let webgl = "";
            try {
                const c = document.createElement('canvas');
                const gl = c.getContext('webgl');
                const dbg = gl && gl.getExtension('WEBGL_debug_renderer_info');
                webgl = dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : 'no_dbg';
            } catch (e) { webgl = 'err:' + e; }
            const r = await fetch('/api/public/announcements');
            const t = await r.text();
            return {status: r.status, len: t.length, head: t.slice(0, 80), webgl, wd: navigator.webdriver};
        }""")
        print("  RESULT:", res)
        ctx.close()
        if b:
            b.close()

run_test("normal_webgl")
run_test("persistent")
