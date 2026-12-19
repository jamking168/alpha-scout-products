#!/usr/bin/env python3
"""SEC 不行动函（no-action letter）索引监视：只看「新增了什么」，不看正文。

为什么（2026-12-19 情报 #30466 / #29547）：
  SEC 两个索引页是 A 级一手信源，公开、免登录、带日期：
    · 公司融资部（Corp Fin）不行动函 —— 2026-12-18 已收录 Equiniti Tokenization Program
    · 投资管理部（IM）不行动函   —— 2026-12-15 已收录 WisdomTree Tokenized ETFs
  这两条都是「代币化证券 / 代币化基金」的监管口径变化，比新闻早、可复算。
  本脚本只做一件事：把两个索引页里带关键词的条目连同日期存进 jsonl，下次跑只报新增。

约束：
  · 只读公开页面；UA 带联系邮箱（SEC 的 fair-access 要求），不登录、不带 cookie；
  · 不改页面、不抓正文 PDF（要读正文另外下）；
  · 首次跑会把历史匹配项全部记为已知（只打印一次），之后只打印新增。

用法：
  python3 sec_na_watch.py                 # 抓取、落盘、只打印新增
  python3 sec_na_watch.py --all           # 顺便打印当前所有匹配条目
  python3 sec_na_watch.py --dry-run       # 不写 state
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

UA = "alpha-scout research contact jamking168@gmail.com"
STATE_DEFAULT = "/home/jam/.hermes/profiles/alpha-scout/state/sec_na_watch.jsonl"

SOURCES = [
    ("corpfin",
     "https://www.sec.gov/rules-regulations/no-action-interpretive-exemptive-letters/division-corporation-finance-no-action"),
    ("im",
     "https://www.sec.gov/investment/investment-management-no-action-letters"),
]

KEYWORDS = re.compile(
    r"tokeniz|equiniti|wisdomtree|onchain|on-chain|digital share|digital asset|"
    r"stablecoin|blockchain|\brwa\b|\btsv\b|tokenized|digital fund",
    re.I)

# 条目：<a href="...">标题</a>, December 18, 2026
ITEM_RE = re.compile(r'<a[^>]+href="([^"]+)"[^>]*>([^<]{5,200})</a>\s*,?\s*'
                     r'([A-Z][a-z]+ \d{1,2}, \d{4})')


def fetch(url: str, timeout: int = 60) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def parse_items(html: str, source: str):
    out, seen = [], set()
    for href, title, date in ITEM_RE.findall(html):
        title = re.sub(r"\s+", " ", title).strip()
        slug = href.rstrip("/").split("/")[-1]
        if slug in seen:
            continue
        seen.add(slug)
        out.append({"id": slug, "source": source, "title": title, "date": date,
                    "url": href if href.startswith("http") else "https://www.sec.gov" + href})
    return out


def load_state(path: str) -> set:
    if not os.path.exists(path):
        return set()
    ids = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                ids.add(json.loads(line)["id"])
            except Exception:
                continue
    return ids


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", default=STATE_DEFAULT)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--timeout", type=int, default=60)
    a = ap.parse_args()

    known = load_state(a.state)
    all_matched, new = [], []
    for source, url in SOURCES:
        try:
            html = fetch(url, a.timeout)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            print("[%s] FETCH_FAIL %s" % (source, str(e)[:120]))
            continue
        items = parse_items(html, source)
        matched = [x for x in items if KEYWORDS.search(x["title"])]
        # 仅保留「看起来是日期」的条目已由正则保证；打印每源计数便于发现改版
        print("[%s] parsed=%d matched=%d" % (source, len(items), len(matched)))
        all_matched.extend(matched)
        for x in matched:
            if x["id"] not in known:
                new.append(x)

    print("known=%d matched_now=%d new=%d" % (len(known), len(all_matched), len(new)))
    for x in new:
        print("  NEW  %-12s %-22s %s" % (x["source"], x["date"], x["title"][:90]))
        print("       %s" % x["url"])
    if a.all:
        for x in sorted(all_matched, key=lambda y: y["date"]):
            print("  ALL  %-8s %-22s %s" % (x["source"], x["date"], x["title"][:90]))

    if new and not a.dry_run:
        os.makedirs(os.path.dirname(a.state), exist_ok=True)
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        with open(a.state, "a", encoding="utf-8") as f:
            for x in new:
                x = dict(x)
                x["first_seen"] = ts
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
        print("appended=%d -> %s" % (len(new), a.state))
    return 0


if __name__ == "__main__":
    sys.exit(main())
