#!/usr/bin/env python3
"""把上游规则编译成 Lito 运行期使用的六个紧凑文件。"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re

from allowlist import apply_allowlist, default_allowlist, format_shadowed, load_allowlist
from source_catalog import default_catalog, load_catalog, metadata_dates
from validate_snapshot import write_manifest


PROC = (
    ":has(", ":has-text(", ":contains(", ":matches-css", ":xpath(", ":upward(",
    ":nth-ancestor(", ":remove(", ":style(", ":min-text-length", ":watch-attr",
    ":matches-attr", ":matches-path", ":matches-property", ":-abp-",
)
DOMAIN_RE = re.compile(r"^\|\|([a-z0-9._\-]+)\^$")
EXCEPTION_RE = re.compile(r"^@@\|\|([a-z0-9._\-]+)(/[^\s$*^|#]+)$", re.I)
HOSTS_RE = re.compile(r"^(?:0\.0\.0\.0|127\.0\.0\.1)\s+([a-z0-9._\-]+)$")
BARE_RE = re.compile(r"^([a-z0-9][a-z0-9.\-]+\.[a-z]{2,})$")


def is_proc(selector: str) -> bool:
    return any(marker in selector for marker in PROC)


def add_specific(specific: dict[str, set[str]], domains: str, selector: str) -> None:
    names = [domain.strip().lower() for domain in domains.split(",") if domain.strip()]
    excluded = [name[1:] for name in names if name.startswith("~")]
    for domain in names:
        if domain.startswith("~"):
            continue
        # `a.com,~b.a.com##x`:端上按整域后缀套用,表达不了「子域除外」,套上去就是在 b.a.com 误藏。
        # 宁可这条在 a.com 上不生效。
        if any(name.endswith("." + domain) for name in excluded):
            continue
        specific.setdefault(domain, set()).add(selector)


def apply_unhide(
    generic: set[str], specific: dict[str, set[str]], unhide: set[tuple[str, str]],
) -> tuple[int, int]:
    """套用上游的 `#@#` 例外。返回 (摘掉的通用选择器数, 摘掉的站点规则数)。

    端上的格式里没有「某站除外」:通用选择器只要有一个站点声明例外,就整条不发;
    站点规则在例外域及其各级父域上摘掉。少藏一处广告,好过把正常内容藏掉。
    """
    dropped_generic = {selector for _, selector in unhide if selector in generic}
    generic -= dropped_generic
    dropped_specific = 0
    for domain, selector in unhide:
        parts = domain.split(".")
        for index in range(len(parts) - 1):
            selectors = specific.get(".".join(parts[index:]))
            if selectors and selector in selectors:
                selectors.discard(selector)
                dropped_specific += 1
    for domain in [domain for domain, selectors in specific.items() if not selectors]:
        del specific[domain]
    return len(dropped_generic), dropped_specific


def write_text(path: pathlib.Path, value: str) -> None:
    path.write_text(value, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("raw", type=pathlib.Path)
    parser.add_argument("output", type=pathlib.Path)
    parser.add_argument("--catalog", type=pathlib.Path, default=default_catalog())
    parser.add_argument("--allowlist", type=pathlib.Path, default=default_allowlist())
    parser.add_argument("--report", type=pathlib.Path)
    args = parser.parse_args()

    raw_dir = args.raw.resolve()
    output = args.output.resolve()
    sources = load_catalog(args.catalog)
    allow = load_allowlist(args.allowlist)
    missing = [source.file for source in sources if not (raw_dir / source.file).is_file()]
    if missing:
        raise SystemExit(f"missing source files: {', '.join(missing)}")

    domains: set[str] = set()
    privacy_domains: set[str] = set()
    network_exceptions: set[str] = set()
    generic: set[str] = set()
    specific: dict[str, set[str]] = {}
    unhide: set[tuple[str, str]] = set()

    for source in sources:
        path = raw_dir / source.file
        with path.open(encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line:
                    continue
                if line[0] in "!#[" and not line.startswith("##"):
                    continue
                if line.startswith("@@"):
                    match = EXCEPTION_RE.match(line)
                    if match:
                        network_exceptions.add((match.group(1) + match.group(2)).lower())
                    continue
                if any(marker in line for marker in ("##", "#@#", "#?#", "#$#", "#%#")):
                    if "#@#" in line and not source.privacy:
                        left, _, selector = line.partition("#@#")
                        for domain in left.split(","):
                            unhide.add((domain.strip().lower(), selector.strip()))
                        continue
                    if any(marker in line for marker in ("#@#", "#?#", "#$#", "#%#")):
                        continue
                    # 隐私源(EasyPrivacy)的零星元素隐藏规则不并入 cosmetic:
                    # 端上隐私拦截只做网络层,隐藏规则混入会让归因口径漂移。
                    if source.privacy:
                        continue
                    left, _, selector = line.partition("##")
                    selector = selector.strip()
                    if not selector or is_proc(selector) or "+js" in selector or selector.startswith("^"):
                        continue
                    if left == "":
                        generic.add(selector)
                    else:
                        add_specific(specific, left, selector)
                    continue
                if source.network:
                    target = domains
                elif source.privacy:
                    target = privacy_domains
                else:
                    continue
                match = DOMAIN_RE.match(line)
                if match:
                    domain = match.group(1).lower().strip(".")
                    if "*" not in domain and "." in domain:
                        target.add(domain)
                    continue
                match = HOSTS_RE.match(line)
                if match:
                    domain = match.group(1).lower().strip(".")
                    if domain != "localhost" and "." in domain:
                        target.add(domain)
                    continue
                match = BARE_RE.match(line)
                if match:
                    target.add(match.group(1).lower().strip("."))

    unhidden_generic, unhidden_specific = apply_unhide(generic, specific, unhide)

    def prune_parents(pool: set[str]) -> set[str]:
        return {
            domain for domain in pool
            if not any(
                ".".join(domain.split(".")[index:]) in pool
                for index in range(1, domain.count(".") + 1)
            )
        }

    # 功能性域名放行(见 allowlist.txt):拦了网站就坏的那些,在编译期摘掉,不指望端上再开例外。
    # 放行被父域盖住 = 端上整域后缀匹配照样拦得住 = 这张表是句空话,必须由人处理,不能默默发一版坏的。
    domains, allowed, shadowed = apply_allowlist(domains, allow)
    privacy_domains, privacy_allowed, privacy_shadowed = apply_allowlist(privacy_domains, allow)
    if shadowed or privacy_shadowed:
        raise SystemExit(
            "allowlisted hosts are shadowed by a blocked parent domain:\n"
            + format_shadowed(shadowed, domains)
            + format_shadowed(privacy_shadowed, privacy_domains)
        )

    before_prune = len(domains)
    domains = prune_parents(domains)
    privacy_before_prune = len(privacy_domains)
    privacy_domains = prune_parents(privacy_domains)
    output.mkdir(parents=True, exist_ok=True)
    write_text(output / "adblock_domains.txt", "\n".join(sorted(domains)))
    write_text(output / "privacy_domains.txt", "\n".join(sorted(privacy_domains)))
    write_text(output / "network_exceptions.txt", "\n".join(sorted(network_exceptions)))
    write_text(output / "cosmetic_generic.txt", "\n".join(sorted(generic)))
    normalized_specific = {host: sorted(selectors) for host, selectors in specific.items()}
    write_text(
        output / "cosmetic_specific.json",
        json.dumps(normalized_specific, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
    )
    source_dates = metadata_dates(raw_dir, sources)
    write_text(
        output / "sources.json",
        json.dumps(source_dates, separators=(",", ":"), sort_keys=True),
    )
    version = os.environ.get("LITO_FILTER_VERSION")
    if version is None:
        version = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d%H%M")
    if not re.fullmatch(r"\d{12}", version):
        raise SystemExit("LITO_FILTER_VERSION must be YYYYMMDDHHmm")
    write_text(output / "version.txt", version + "\n")
    write_manifest(output, version)

    specific_rules = sum(len(selectors) for selectors in normalized_specific.values())
    report = {
        "schema": 1,
        "version": version,
        "sources": source_dates,
        "counts": {
            "domains_before_parent_prune": before_prune,
            "domains": len(domains),
            "privacy_domains_before_parent_prune": privacy_before_prune,
            "privacy_domains": len(privacy_domains),
            "allowlisted_removed": len(allowed),
            "allowlisted_removed_privacy": len(privacy_allowed),
            "network_exceptions": len(network_exceptions),
            "cosmetic_unhidden_generic": unhidden_generic,
            "cosmetic_unhidden_specific": unhidden_specific,
            "cosmetic_generic": len(generic),
            "cosmetic_specific_hosts": len(normalized_specific),
            "cosmetic_specific_rules": specific_rules,
        },
        "source_sha256": {
            source.id: hashlib.sha256((raw_dir / source.file).read_bytes()).hexdigest()
            for source in sources
        },
    }
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"allowlisted      : {len(allowed):>7} + {len(privacy_allowed)} privacy"
          f"{' ' + ', '.join(sorted(allowed | privacy_allowed)) if allowed or privacy_allowed else ''}")
    print(f"parent-pruned    : {before_prune:>7} -> {len(domains)}")
    print(f"privacy pruned   : {privacy_before_prune:>7} -> {len(privacy_domains)}")
    print(f"sources          : {source_dates}")
    print(f"version          : {version}")
    print(f"domains          : {len(domains):>7}")
    print(f"privacy domains  : {len(privacy_domains):>7}")
    print(f"network except   : {len(network_exceptions):>7}  path prefixes")
    print(f"cosmetic generic : {len(generic):>7}  selectors")
    print(f"cosmetic specific: {len(normalized_specific):>7}  hosts / {specific_rules} rules")


if __name__ == "__main__":
    main()
