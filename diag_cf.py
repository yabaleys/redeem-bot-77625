#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys, os, json, time, urllib.request
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

px = os.environ.get("PROXY_URL", "")
from patchright.sync_api import sync_playwright

print("=== 1. patchright chrome + webgl + click at t>=8s ===")
with sync_playwright() as p:
    b = p.chromium.launch(
        headless=False,
        channel="chrome",
        proxy={"server": px} if px else None,
        args=[
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--use-gl=angle",
            "--use-angle=swiftshader",
            "--enable-webgl",
            "--enable-unsafe-swiftshader",
            "--ignore-gpu-blocklist",
        ],
    )
    ctx = b.new_context(locale="zh-CN", timezone_id="Asia/Shanghai")
    pg = ctx.new_page()
    pg.goto("https://ly.77625.xyz/", wait_until="domcontentloaded", timeout=45000)
    last_click = -10
    for i in range(18):
        pg.wait_for_timeout(2000)
        try:
            title = pg.title()
        except Exception:
            title = "<nav>"
        cookies = [c["name"] for c in ctx.cookies()]
        has_cf = "cf_clearance" in cookies
        if i in (0, 3, 5, 7, 10, 14, 17) or has_cf:
            print(f"  t={(i+1)*2}s title={title!r} cf={has_cf} cookies={cookies}")
        if i >= 3 and (i - last_click) >= 4 and not has_cf:
            for fr in pg.frames:
                if "challenges.cloudflare.com" in fr.url:
                    try:
                        box = fr.frame_element().bounding_box()
                        if box and box["width"] > 0 and box["height"] > 0:
                            pg.mouse.move(box["x"] + 28, box["y"] + box["height"] / 2, steps=8)
                            pg.mouse.click(box["x"] + 28, box["y"] + box["height"] / 2)
                            last_click = i
                            print(f"  clicked at t={(i+1)*2}s box={box}")
                            break
                    except Exception as e:
                        print("  click err:", e)
        if has_cf and title not in ("", "Just a moment...", "请稍候…", "<nav>"):
            break
    res = pg.evaluate("""async () => {
        const r = await fetch('/api/public/announcements');
        const t = await r.text();
        return {status: r.status, len: t.length, head: t.slice(0, 80)};
    }""")
    print("  PATCHRIGHT_RES:", res)
    b.close()
