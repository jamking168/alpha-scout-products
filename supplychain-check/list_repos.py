#!/usr/bin/env python3
"""列出 GitHub 账号下的仓库（只读），用于挑选体检样本。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import supplychain_check as sc

tok = sc.load_token()
print("token:", "SET" if tok else "UNSET")
data = sc.http_json(sc.API + "/user/repos?per_page=100&sort=pushed&affiliation=owner", tok)
for r in data:
    print("%-40s private=%-5s stars=%-4s pushed=%s" %
          (r["full_name"], r["private"], r["stargazers_count"], r["pushed_at"][:10]))
print("total:", len(data))
