#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从环境变量 PROXY_NODE 生成 mihomo 配置，并在本地拉起 mixed-port=7890 代理。
PROXY_NODE 支持：
1. Clash/mihomo 节点 JSON 对象或 JSON 数组（完整保留 ech-opts / client-fingerprint / ws-opts 等字段）
2. 一条或多条节点链接（vless://... / trojan://... / ss://...，换行分隔）
"""
import sys, os, json, time, base64, socket, subprocess, urllib.parse, urllib.request

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def _parse_vless(uri, idx):
    u = urllib.parse.urlparse(uri)
    qs = urllib.parse.parse_qs(u.query, keep_blank_values=True)
    q = lambda k, d="": (qs.get(k) or [d])[0]
    name = urllib.parse.unquote(u.fragment) or ("vless-%d" % idx)
    net = q("type", "tcp").lower()
    sec = q("security", "").lower()
    p = {
        "name": name,
        "type": "vless",
        "server": u.hostname,
        "port": int(u.port or 443),
        "uuid": urllib.parse.unquote(u.username or ""),
        "network": net,
    }
    if sec in ("tls", "reality"):
        p["tls"] = True
        if q("sni"):
            p["servername"] = q("sni")
        if q("fp"):
            p["client-fingerprint"] = q("fp")
        if q("allowInsecure") in ("1", "true"):
            p["skip-cert-verify"] = True
        if q("alpn"):
            p["alpn"] = [x.strip() for x in q("alpn").split(",") if x.strip()]
    if q("ech"):
        p["ech-opts"] = {"enable": True, "config": q("ech")}
    if net == "ws":
        ws = {"path": q("path", "/")}
        if q("host"):
            ws["headers"] = {"Host": q("host")}
        p["ws-opts"] = ws
    elif net == "grpc" and q("serviceName"):
        p["grpc-opts"] = {"grpc-service-name": q("serviceName")}
    return p


def _parse_trojan(uri, idx):
    u = urllib.parse.urlparse(uri)
    qs = urllib.parse.parse_qs(u.query, keep_blank_values=True)
    q = lambda k, d="": (qs.get(k) or [d])[0]
    p = {
        "name": urllib.parse.unquote(u.fragment) or ("trojan-%d" % idx),
        "type": "trojan",
        "server": u.hostname,
        "port": int(u.port or 443),
        "password": urllib.parse.unquote(u.username or ""),
    }
    if q("sni"):
        p["sni"] = q("sni")
    if q("fp"):
        p["client-fingerprint"] = q("fp")
    if q("allowInsecure") in ("1", "true"):
        p["skip-cert-verify"] = True
    if q("type", "").lower() == "ws":
        p["network"] = "ws"
        ws = {"path": q("path", "/")}
        if q("host"):
            ws["headers"] = {"Host": q("host")}
        p["ws-opts"] = ws
    return p


def _parse_ss(uri, idx):
    u = urllib.parse.urlparse(uri)
    name = urllib.parse.unquote(u.fragment) or ("ss-%d" % idx)
    raw_auth = urllib.parse.unquote(u.username or "")
    if u.password is not None:
        cipher, pwd = raw_auth, urllib.parse.unquote(u.password)
    else:
        pad = raw_auth + "=" * (-len(raw_auth) % 4)
        dec = base64.urlsafe_b64decode(pad.encode()).decode("utf-8")
        cipher, pwd = dec.split(":", 1)
    return {
        "name": name,
        "type": "ss",
        "server": u.hostname,
        "port": int(u.port),
        "cipher": cipher,
        "password": pwd,
    }


def parse_nodes(raw):
    s = (raw or "").strip()
    if not s:
        raise ValueError("PROXY_NODE is empty")
    if s[0] in ("{", "["):
        data = json.loads(s)
        nodes = data if isinstance(data, list) else [data]
        for i, n in enumerate(nodes):
            if not isinstance(n, dict) or not n.get("server") or not n.get("type"):
                raise ValueError("invalid node dict at %d" % i)
            n.setdefault("name", "node-%d" % i)
        return nodes

    nodes = []
    seen = set()
    for idx, line in enumerate(s.splitlines()):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("vless://"):
            n = _parse_vless(line, idx)
        elif line.startswith("trojan://"):
            n = _parse_trojan(line, idx)
        elif line.startswith("ss://"):
            n = _parse_ss(line, idx)
        else:
            raise ValueError("unsupported node URI scheme at line %d" % (idx + 1))
        base_name = n["name"]
        k = 1
        while n["name"] in seen:
            k += 1
            n["name"] = "%s-%d" % (base_name, k)
        seen.add(n["name"])
        nodes.append(n)
    if not nodes:
        raise ValueError("no valid proxy nodes found")
    return nodes


def build_config(raw, port=7890):
    nodes = parse_nodes(raw)
    names = [n["name"] for n in nodes]
    group = {
        "name": "AUTO",
        "type": "url-test" if len(names) > 1 else "select",
        "proxies": names,
    }
    if len(names) > 1:
        group["url"] = "https://www.gstatic.com/generate_204"
        group["interval"] = 120
        group["tolerance"] = 150
        group["lazy"] = False
    return {
        "mixed-port": port,
        "allow-lan": False,
        "mode": "rule",
        "log-level": "warning",
        "ipv6": False,
        "unified-delay": True,
        "tcp-concurrent": True,
        "dns": {
            "enable": True,
            "ipv6": False,
            "enhanced-mode": "redir-host",
            "default-nameserver": ["1.1.1.1", "8.8.8.8"],
            "nameserver": ["https://1.1.1.1/dns-query", "https://dns.google/dns-query"],
        },
        "proxies": nodes,
        "proxy-groups": [group],
        "rules": ["MATCH,AUTO"],
    }


def wait_port(port, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.3)
    return False


def main():
    raw = os.environ.get("PROXY_NODE", "")
    port = int(os.environ.get("MIHOMO_PORT", "7890"))
    cfg_path = sys.argv[1] if len(sys.argv) > 1 else "/tmp/mihomo-cfg.json"
    cfg = build_config(raw, port=port)
    os.makedirs(os.path.dirname(os.path.abspath(cfg_path)), exist_ok=True)
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    print(json.dumps({"ok": True, "nodes": len(cfg["proxies"]), "port": port}))

    if "--write-only" in sys.argv:
        return

    bin_path = os.environ.get("MIHOMO_BIN", "/tmp/mihomo")
    work_dir = os.path.dirname(os.path.abspath(cfg_path))
    pid_file = os.path.join(work_dir, "mihomo.pid")
    log_file = os.path.join(work_dir, "mihomo.log")
    with open(log_file, "w") as lf:
        p = subprocess.Popen(
            [bin_path, "-d", work_dir, "-f", cfg_path],
            stdout=lf, stderr=subprocess.STDOUT, start_new_session=True,
        )
    with open(pid_file, "w") as pf:
        pf.write(str(p.pid))

    if not wait_port(port, timeout=15):
        raise RuntimeError("mihomo port %d not listening" % port)

    # 预热一次 url-test 并核对出口是否连通
    op = urllib.request.build_opener(urllib.request.ProxyHandler({
        "http": "http://127.0.0.1:%d" % port,
        "https": "http://127.0.0.1:%d" % port,
    }))
    for _ in range(5):
        try:
            with op.open("https://api.ipify.org", timeout=10) as r:
                ip = r.read().decode().strip()
                print("mihomo ready, exit_ip_prefix=" + ".".join(ip.split(".")[:2]) + ".*.*")
                return
        except Exception:
            time.sleep(1.5)
    print("mihomo listening (probe timeout, continuing)")


if __name__ == "__main__":
    main()
