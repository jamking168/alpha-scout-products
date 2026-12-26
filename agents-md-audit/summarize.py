#!/usr/bin/env python3
"""summarize.py — 把 agents_md_audit.py 的 JSON 打成一张表（每域两行）。"""
import json
import sys

p = sys.argv[1] if len(sys.argv) > 1 else "data-agents-md-20261227.json"
d = json.load(open(p, encoding="utf-8"))
print("generated_at", d["generated_at"], "domains", d["domains"], d["verdicts"])
for r in d["records"]:
    for f in r["files"]:
        extra = ""
        if f.get("directive_hits"):
            extra = " hits=%d" % f["directive_hits"]
        if f.get("headings"):
            extra += " h=" + " | ".join(h[:40] for h in f["headings"][:4])
        print("%-24s %-12s %-8s %-6s%s" % (r["domain"], f["path"], f["status"],
                                           f["verdict"], extra))
