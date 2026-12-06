#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe.py 逻辑测试：站点被挡不动作 / 放行且带 key 则 PATCH 恢复 / 无 key 不动作。"""
import sys, os, io, contextlib, json
sys.stdout.reconfigure(encoding="utf-8")
import probe

calls = []

def run_case(cf_status, cf_body, key):
    calls.clear()
    probe.CJ_KEY = key
    probe.cf_get_ann = lambda: (cf_status, cf_body)
    def fake_cj(method, path, body=None):
        calls.append((method, path, body))
        if method == "GET":
            return 200, json.dumps({"jobDetails": {"enabled": True, "url": "x"}})
        return 200, "{}"
    probe.cj_request = fake_cj
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        probe.main()
    return buf.getvalue()

# 1) 403 challenge -> 不动作
out = run_case(403, "<html>Just a moment...</html>", "fakekey")
d = json.loads(out.splitlines()[0])
assert d["probe_status"] == 403 and d["site_up"] is False
assert "STILL_BLOCKED" in out and calls == [], "被挡必须不碰 cron"
print("case1 blocked: OK")

# 2) 200 + key -> PATCH enabled=true + GET 读回
out = run_case(200, '{"announcements":[]}', "fakekey")
d = json.loads(out.splitlines()[0])
assert d["site_up"] is True
assert ("PATCH", "jobs/9005874", {"job": {"enabled": True}}) in calls, "必须 PATCH 恢复"
assert ("GET", "jobs/9005874", None) in calls, "必须读回验证"
assert "RESUME_VERIFY enabled=True" in out
print("case2 resume: OK")

# 3) 200 但无 key -> 提示无法恢复，不 PATCH
out = run_case(200, '{"announcements":[]}', "")
assert "CRONJOB_API_KEY missing" in out and calls == [], "无 key 不得动作"
print("case3 no-key: OK")

print("ALL PASS")
