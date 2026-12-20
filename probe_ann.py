#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys, os, json
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
import run_once as R

bc = R._BrowserClient()
ok = bc.start(wait_sec=90)
print("PROBE_START", ok, bc.diag)
if ok:
    st, body = R.get(bc, "/api/public/announcements")
    print("PROBE_ANN_STATUS", st)
    if st == 200:
        anns = json.loads(body).get("announcements") or []
        for a in anns[:5]:
            print("ANN", json.dumps({
                "id": a.get("id"),
                "title": a.get("title"),
                "created_at": a.get("created_at"),
                "content": a.get("content"),
                "extracted": R.extract_codes(a.get("content", "")),
                "honeypot": R.is_honeypot(a),
            }, ensure_ascii=False))
bc.close()
