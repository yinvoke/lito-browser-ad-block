#!/usr/bin/env python3
"""功能性域名放行表:编译期从拦截表里摘掉「拦了网站就坏」的那些域名。"""

from __future__ import annotations

import pathlib
import re


HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?\.[a-z0-9-]+$")


def default_allowlist() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parent.parent / "allowlist.txt"


def load_allowlist(path: pathlib.Path | None = None) -> set[str]:
    """读放行表。行内 `#` 之后是注释;主机名一律小写、必须是合法形态(拼错就等于没放行)。"""
    text = (path or default_allowlist()).read_text(encoding="utf-8")
    hosts: set[str] = set()
    for number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.split("#", 1)[0].strip().lower().strip(".")
        if not line:
            continue
        if not HOST_RE.fullmatch(line):
            raise ValueError(f"allowlist.txt:{number}: not a host name: {raw_line.strip()!r}")
        hosts.add(line)
    if not hosts:
        raise ValueError("allowlist.txt is empty")
    return hosts


def parents(host: str) -> list[str]:
    """host 的各级父域(不含自身)。端上是整域后缀匹配,父域在表里等于这条也被拦着。"""
    parts = host.split(".")
    return [".".join(parts[index:]) for index in range(1, len(parts) - 1)]


def apply_allowlist(pool: set[str], allow: set[str]) -> tuple[set[str], set[str], set[str]]:
    """返回 (摘干净的表, 实际摘掉的, 被父域盖住因而放行无效的)。

    盖没盖住要按**摘完之后**的表算:放行表里父子同列是常态(hcaptcha.com 与 js.hcaptcha.com),
    按摘之前的表算,父域自己会把儿子判成「被盖住」,报一个根本不存在的冲突。
    """
    removed = pool & allow
    kept = pool - removed
    shadowed = {host for host in allow if any(parent in kept for parent in parents(host))}
    return kept, removed, shadowed


def format_shadowed(shadowed: set[str], pool: set[str]) -> str:
    lines = []
    for host in sorted(shadowed):
        blockers = [parent for parent in parents(host) if parent in pool]
        lines.append(f"  {host} <- {', '.join(blockers)}")
    return "\n".join(lines)
