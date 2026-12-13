#!/usr/bin/env python3
"""修复华为云内网环境调用 SIS 报 401 SIS.0035 "inner network client" 的问题。

原理：华为云 VPC / K8s 内网会把 sis-ext.cn-north-4.myhuaweicloud.com 解析到内网
接入点（100.125.x），SIS 据此判定为"内网客户端"并拒绝外网端点调用（SIS.0035）。
把该域名在 /etc/hosts 指向其真实公网 IP，请求即走公网出口，SIS 按外网客户端放行
（与 ECS 上 `--add-host` 同一思路）。

特性：
- 用公共 DoH 动态解析公网 A 记录（IP 变化可跟随），失败回退到兜底 IP；
- 原地改写 /etc/hosts（r+ 模式，兼容容器 bind-mount，不做 rename），自动去重、幂等；
- 仅在类 Unix 环境生效，Windows 直接跳过。

注意：/etc/hosts 是易失的，pod / 容器重启后会重置；应在每次启动服务前执行
（幂等，可重复运行）：

    sudo python scripts/fix_sis_hosts.py && python -m app.main
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

DOMAIN = "sis-ext.cn-north-4.myhuaweicloud.com"
FALLBACK_IP = "119.3.251.87"
HOSTS_PATH = Path("/etc/hosts")
# 公共 DoH（阿里），走 HTTPS，华为云内网通常可达；按顺序尝试
DOH_URLS = (
    "https://223.5.5.5/resolve",
    "https://dns.alidns.com/resolve",
)


def _doh(name: str, timeout: float) -> dict | None:
    for base in DOH_URLS:
        url = f"{base}?name={name}&type=A"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except Exception:
            continue
    return None


def resolve_public_ip(timeout: float = 6.0) -> str:
    payload = _doh(DOMAIN, timeout)
    if payload:
        answers = payload.get("Answer") or []
        ips = [str(a.get("data", "")) for a in answers if a.get("type") == 1]
        if ips:
            return ips[0]
        # 只有 CNAME 时，跟随一条再解析 A
        cnames = [str(a.get("data", "")) for a in answers if a.get("type") == 5]
        if cnames:
            sub = _doh(cnames[0], timeout)
            if sub:
                ips = [str(a.get("data", "")) for a in (sub.get("Answer") or []) if a.get("type") == 1]
                if ips:
                    return ips[0]
    return FALLBACK_IP


def patch_hosts(ip: str) -> bool:
    if not HOSTS_PATH.exists():
        print("跳过：当前环境没有 /etc/hosts（非类 Unix 系统）")
        return False
    try:
        with open(HOSTS_PATH, "r+", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
            kept = [line for line in lines if DOMAIN not in line]
            kept.append(f"{ip} {DOMAIN}")
            handle.seek(0)
            handle.write("\n".join(kept) + "\n")
            handle.truncate()
    except Exception as error:  # noqa: BLE001
        print(f"写入 /etc/hosts 失败（可能需 sudo）：{error}")
        return False
    print(f"OK: {DOMAIN} -> {ip}")
    return True


def main() -> int:
    if sys.platform.startswith("win"):
        print("Windows 环境跳过（此脚本用于华为云 Linux / 容器部署）")
        return 0
    ip = resolve_public_ip()
    print(f"SIS 公网 IP: {ip}")
    return 0 if patch_hosts(ip) else 1


if __name__ == "__main__":
    sys.exit(main())