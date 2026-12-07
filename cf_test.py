#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys, time
sys.stdout.reconfigure(encoding="utf-8")

def test_lib(name, sync_fn, use_channel=True):
    print(f"=== Testing {name} ===")
    try:
        with sync_fn() as p:
            kw = dict(headless=False, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
            if use_channel:
                kw["channel"] = "chrome"
            b = p.chromium.launch(**kw)
            ctx = b.new_context(locale="zh-CN", timezone_id="Asia/Shanghai")
            pg = ctx.new_page()
            resp = pg.goto("https://ly.77625.xyz/", wait_until="domcontentloaded", timeout=45000)
            print("Initial:", resp.status if resp else None, repr(pg.title()))
            for i in range(18):
                pg.wait_for_timeout(1500)
                try:
                    title = pg.title()
                except Exception:
                    title = "<nav>"
                cookies = {c["name"]: c["value"] for c in ctx.cookies()}
                has_cf = "cf_clearance" in cookies
                print(f"  t={(i+1)*1.5:.1f}s title={title!r} has_cf={has_cf}")
                if has_cf and title not in ("Just a moment...", "请稍候…", "<nav>"):
                    break
            res = pg.evaluate("""async () => {
                const r = await fetch('/api/public/announcements');
                const t = await r.text();
                return {status: r.status, len: t.length, head: t.slice(0, 140)};
            }""")
            print("  fetch announcements:", res)
            print("  cookies:", [(c["name"], len(c["value"])) for c in ctx.cookies()])
            b.close()
            return res.get("status") == 200
    except Exception as e:
        print("  ERR:", str(e)[:200])
        return False

from patchright.sync_api import sync_playwright as pr_sync
ok = test_lib("patchright-chrome", pr_sync, use_channel=True)
print("RESULT_PATCHRIGHT:", ok)
