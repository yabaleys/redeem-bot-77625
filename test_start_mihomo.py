#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单元测试 start_mihomo.py：JSON 对象/数组、vless/trojan/ss URI 解析、去重与配置生成。"""
import sys, json
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import start_mihomo

# 1. Clash JSON 列表（含 ech-opts）
raw_json = json.dumps([
    {
        "name": "SIN-SG-44M",
        "type": "vless",
        "server": "example.com",
        "port": 443,
        "uuid": "11111111-1111-1111-1111-111111111111",
        "tls": True,
        "client-fingerprint": "chrome",
        "ech-opts": {"enable": True, "query-server-name": "cloudflare-ech.com"},
        "network": "ws",
        "ws-opts": {"path": "/ws", "headers": {"Host": "example.com"}},
    },
    {
        "name": "NRT-JP",
        "type": "vless",
        "server": "example2.com",
        "port": 443,
        "uuid": "22222222-2222-2222-2222-222222222222",
        "tls": True,
        "network": "ws",
        "ws-opts": {"path": "/"},
    },
])
cfg1 = start_mihomo.build_config(raw_json, port=17890)
assert cfg1["mixed-port"] == 17890
assert len(cfg1["proxies"]) == 2
assert cfg1["proxies"][0]["ech-opts"]["enable"] is True
assert cfg1["proxy-groups"][0]["type"] == "fallback"
assert cfg1["proxy-groups"][0]["proxies"] == ["SIN-SG-44M", "NRT-JP"]
assert cfg1["rules"] == ["MATCH,AUTO"]

# 2. vless:// + trojan:// + ss:// URI 多行解析及重名去重
uris = "\n".join([
    "vless://11111111-1111-1111-1111-111111111111@kr.example.com:443?encryption=none&security=tls&sni=kr.example.com&fp=chrome&type=ws&host=kr.example.com&path=%2Fws#KRNode",
    "trojan://secretpass@tr.example.com:443?sni=tr.example.com&fp=chrome&type=ws&path=%2Ft#KRNode",
    "ss://YWVzLTEyOC1nY206cGFzcw==@ss.example.com:8388#SSNode",
])
cfg2 = start_mihomo.build_config(uris, port=7890)
assert len(cfg2["proxies"]) == 3
assert [p["name"] for p in cfg2["proxies"]] == ["KRNode", "KRNode-2", "SSNode"]
assert cfg2["proxies"][0]["ws-opts"] == {"path": "/ws", "headers": {"Host": "kr.example.com"}}
assert cfg2["proxies"][1]["type"] == "trojan" and cfg2["proxies"][1]["password"] == "secretpass"
assert cfg2["proxies"][2]["cipher"] == "aes-128-gcm" and cfg2["proxies"][2]["password"] == "pass"

# 3. 单节点 -> select 组
cfg3 = start_mihomo.build_config(json.dumps(json.loads(raw_json)[0]))
assert cfg3["proxy-groups"][0]["type"] == "select"

print("ALL PASS")
