#!/usr/bin/env python3
"""看某仓库的检查明细（复核假阳性用）。"""
import json
import sys

path = sys.argv[1]
want = sys.argv[2] if len(sys.argv) > 2 else None
d = json.load(open(path, encoding="utf-8"))
for r in d["rows"]:
    if want and r["repo"] != want:
        continue
    print("==", r["repo"], r["grade"], "workflows=%s" % r.get("workflow_count"), r.get("error", ""))
    for k, v in r.get("checks", {}).items():
        print("  %-16s %-4s %s" % (k, v["verdict"], v["detail"]))
        for e in v.get("examples", []):
            print("      -", e)
