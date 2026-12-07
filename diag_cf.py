#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys, os, urllib.request
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

px = os.environ.get("PROXY_URL", "")
if px:
    op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": px, "https": px}))
    for i in range(3):
        try:
            req = urllib.request.Request("https://ly.77625.xyz/cdn-cgi/trace", headers={"User-Agent": "Mozilla/5.0", "Connection": "close"})
            with op.open(req, timeout=10) as r:
                lines = [l for l in r.read().decode().splitlines() if l.startswith(("ip=", "colo=", "loc="))]
                print(f"TRACE_{i}:", " ".join(lines))
        except Exception as e:
            print(f"TRACE_{i}_ERR:", e)

print("=== 1. camoufox ===")
try:
    from camoufox.sync_api import Camoufox
    with Camoufox(headless=False, proxy={"server": px} if px else None, geoip=True, humanize=True) as b:
        pg = b.new_page()
        pg.goto("https://ly.77625.xyz/", wait_until="domcontentloaded", timeout=45000)
        last_click = -10
        for i in range(18):
            pg.wait_for_timeout(2000)
            try:
                title = pg.title()
            except Exception:
                title = "<nav>"
            cks = [(c["domain"], c["name"], c["value"][:18]) for c in pg.context.cookies()]
            has_cf = any(n == "cf_clearance" for _, n, _ in cks)
            if i in (0, 3, 6, 10, 14, 17) or (has_cf and "Just a moment" not in title and "请稍候" not in title):
                print(f"  t={(i+1)*2}s title={title!r} cf={has_cf} cks={cks}")
            if i >= 2 and (i - last_click) >= 4 and not has_cf:
                for fr in pg.frames:
                    if "challenges.cloudflare.com" in fr.url:
                        try:
                            box = fr.frame_element().bounding_box()
                            if box and box["width"] > 0 and box["height"] > 0:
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
        print("  CAMOUFOX_RES:", res)
except Exception as e:
    print("  CAMOUFOX_ERR:", repr(e))

if px:
    op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": px, "https": px}))
    try:
        req = urllib.request.Request("https://ly.77625.xyz/cdn-cgi/trace", headers={"User-Agent": "Mozilla/5.0", "Connection": "close"})
        with op.open(req, timeout=10) as r:
            lines = [l for l in r.read().decode().splitlines() if l.startswith(("ip=", "colo=", "loc="))]
            print("TRACE_AFTER:", " ".join(lines))
    except Exception as e:
        print("TRACE_AFTER_ERR:", e)
