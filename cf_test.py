#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys
sys.stdout.reconfigure(encoding="utf-8")

from patchright.sync_api import sync_playwright

print("=== Testing patchright-chrome (default runner locale) ===")
with sync_playwright() as p:
    b = p.chromium.launch(
        channel="chrome",
        headless=False,
        args=["--no-sandbox", "--disable-dev-shm-usage"]
    )
    ctx = b.new_context()
    pg = ctx.new_page()
    resp = pg.goto("https://ly.77625.xyz/", wait_until="domcontentloaded", timeout=45000)
    print("Initial:", resp.status if resp else None, repr(pg.title()))
    for i in range(15):
        pg.wait_for_timeout(1500)
        try:
            title = pg.title()
        except Exception:
            title = "<nav>"
        cookies = {c["name"]: c["value"] for c in ctx.cookies()}
        has_cf = "cf_clearance" in cookies
        if i % 3 == 0 or has_cf:
            print(f"  t={(i+1)*1.5:.1f}s title={title!r} has_cf={has_cf}")
        if has_cf and "Just a moment" not in title and "请稍候" not in title:
            break
    res = pg.evaluate("""async () => {
        const r = await fetch('/api/public/announcements');
        const t = await r.text();
        return {status: r.status, len: t.length, head: t.slice(0, 140)};
    }""")
    print("  fetch announcements:", res)
    b.close()
