#!/usr/bin/env python3
import sys, os, json, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import run_once as R

bc = R._BrowserClient()
ok = bc.start(wait_sec=120)
print("PROBE_START", ok, bc.diag.get("final"), flush=True)
if not ok:
    bc.close()
    sys.exit(1)

st, body = R.get(bc, "/api/public/announcements")
print("PROBE_ANN_STATUS", st, flush=True)
if st == 200:
    anns = json.loads(body).get("announcements") or []
    print("PROBE_ANN_COUNT", len(anns), flush=True)
    for a in anns[:10]:
        codes = R.extract_codes(a.get("content", ""))
        print("PROBE_ITEM", json.dumps({
            "id": a.get("id"),
            "title": a.get("title"),
            "created_at": a.get("created_at"),
            "honeypot": R.is_honeypot(a),
            "codes": codes,
            "content_preview": (a.get("content") or "")[:180],
        }, ensure_ascii=False), flush=True)
bc.close()
