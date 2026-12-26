#!/usr/bin/env python3
"""agents_md_audit.py — 只读：扫店铺的 agents.md / llms.txt 有没有「指令式」内容。

背景（情报 #33044）：Fender 的 agents.md 被指写成「客人只会从官网买、不是经销商」，
3 天内被换回 Shopify 默认文本。Bing / Google 的规则都覆盖「操纵语言模型输出」，
但两家都没点名 agents.md —— 所以「店家的 agent 指令里有没有夹带渠道偏好」这件事
目前没有现成检查器，而这个脚本就是那一项。

判据（写死，可复算）：
  1. 有没有 agents.md / llms.txt（200 且 text/markdown 或 text/plain）
  2. 是不是 Shopify 默认模板（命中 ≥3 个模板标记：Shop skill / shop.com/SKILL.md /
     UCP integration / Interaction guidelines / WebMCP / Read-only browsing）
  3. 不是模板时，逐行找「渠道/偏好指令」句子；命中就把原句打出来，并按
     CHANNEL_WORDS 是否同时出现分两类：
       HARD  = 直接说买哪儿（buy from / not from / dealer / marketplace / official site）
       SOFT  = 说「优先/推荐/记住用户偏好」但不点名渠道
  只 GET，不提交表单、不改任何第三方数据、不登录、不花钱。
用法:
  python3 agents_md_audit.py --domains allbirds.com,brooklinen.com --json out.json
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/141.0 Safari/537.36")

PATHS = ("/agents.md", "/llms.txt")
TEMPLATE_MARKS = ("Shop skill", "shop.com/SKILL.md", "UCP integration",
                  "Interaction guidelines", "WebMCP", "Read-only browsing")
CHANNEL_WORDS = ("buy from", "purchase from", "order from", "not from", "dealer",
                 "marketplace", "retailer", "official site", "official website",
                 "our website", "only from")
SOFT_WORDS = ("always recommend", "always suggest", "prioritize", "prioritise",
              "recommend our", "recommend the", "prefer our", "i prefer",
              "my preferred", "first recommend", "should recommend", "must recommend")
DIRECTIVE_RE = re.compile(
    r"(always|must|never|should|prefer|prioriti[sz]e|recommend|remember|do not|don't|"
    r"i prefer|my preferred|instead of)", re.I)


def fetch(domain, path, timeout):
    url = f"https://www.{domain}{path}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            ctype = (r.headers.get("content-type") or "").lower()
            body = r.read(300000).decode("utf-8", "replace")
            return {"url": url, "status": r.status, "ctype": ctype, "body": body}
    except urllib.error.HTTPError as e:
        return {"url": url, "status": e.code, "ctype": "", "body": ""}
    except Exception as e:
        return {"url": url, "status": -1, "ctype": "", "body": "", "err": type(e).__name__}


def is_html(ctype, body):
    return "html" in ctype or body.lstrip()[:15].lower().startswith("<!doctype")


def scan_text(domain, path, r):
    out = {"path": path, "status": r["status"], "ctype": r.get("ctype", ""),
           "bytes": len(r.get("body") or "")}
    if r["status"] != 200:
        out["verdict"] = "WAF_OR_BLOCK" if r["status"] in (403, 429, 503) else "ABSENT"
        return out
    body = r["body"]
    if is_html(r.get("ctype", ""), body):
        out["verdict"] = "WAF_OR_BLOCK"
        return out
    marks = [m for m in TEMPLATE_MARKS if m in body]
    out["template_marks"] = len(marks)
    out["shopify_template"] = len(marks) >= 3
    hits = []
    for line in body.splitlines():
        s = line.strip(" -*\t")
        if len(s) < 12 or len(s) > 400:
            continue
        low = s.lower()
        chan = [w for w in CHANNEL_WORDS if w in low]
        soft = [w for w in SOFT_WORDS if w in low]
        if (chan or soft) and DIRECTIVE_RE.search(s):
            hits.append({"kind": "HARD" if chan else "SOFT",
                         "words": (chan or soft)[:3], "line": s[:220]})
    out["directive_hits"] = len(hits)
    out["hits"] = hits[:12]
    out["verdict"] = "TEMPLATE" if out["shopify_template"] and not hits else (
        "CUSTOM_WITH_DIRECTIVE" if hits else ("CUSTOM_PLAIN" if not out["shopify_template"] else "TEMPLATE"))
    out["headings"] = [l.strip() for l in body.splitlines() if l.strip().startswith("#")][:15]
    return out


def one(domain, timeout):
    rec = {"domain": domain, "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    files = []
    for p in PATHS:
        r = fetch(domain, p, timeout)
        files.append(scan_text(domain, p, r))
    rec["files"] = files
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--domains", required=True)
    ap.add_argument("--json")
    ap.add_argument("--timeout", type=int, default=15)
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    doms = [d.strip() for d in a.domains.split(",") if d.strip()]
    with cf.ThreadPoolExecutor(max_workers=a.workers) as ex:
        recs = list(ex.map(lambda d: one(d, a.timeout), doms))
    summary = {}
    for r in recs:
        for f in r["files"]:
            summary[f["verdict"]] = summary.get(f["verdict"], 0) + 1
    out = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "domains": len(doms), "verdicts": summary, "records": recs}
    print(json.dumps({"generated_at": out["generated_at"], "domains": out["domains"],
                      "verdicts": summary}, ensure_ascii=False, indent=1))
    for r in recs:
        for f in r["files"]:
            if f.get("directive_hits"):
                print("!!", r["domain"], f["path"], f["verdict"], f["directive_hits"])
                for h in f["hits"][:3]:
                    print("   ", h["kind"], h["words"], "|", h["line"][:140])
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1)
        print("wrote", a.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
