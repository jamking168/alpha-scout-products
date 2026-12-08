#!/usr/bin/env python3
"""汇总 pqc_baseline CSV：只做计数与分组，不加工口径。"""
import csv
import sys
from collections import Counter

path = sys.argv[1]
rows = list(csv.DictReader(open(path, encoding="utf-8")))
ok = [r for r in rows if not r.get("error")]
err = [r for r in rows if r.get("error")]

print("rows:", len(rows), "ok:", len(ok), "err:", len(err))
print("tls:", dict(Counter(r["tls_version"] for r in ok)))
print("kex:", dict(Counter(r["kex_group"] for r in ok)))
print("leaf_key:", dict(Counter(r["leaf_key_alg"] for r in ok)))
print("leaf_curve:", dict(Counter(r["leaf_curve"] or "-" for r in ok)))
print("leaf_sig:", dict(Counter(r["leaf_sig_alg"] for r in ok)))
print("pq_kex:", dict(Counter(r["pq_kex"] for r in ok)))
pq_sig = [r for r in ok if "ml-dsa" in (r["leaf_sig_alg"] or "").lower()
          or "slh-dsa" in (r["leaf_sig_alg"] or "").lower()
          or "dilithium" in (r["leaf_sig_alg"] or "").lower()]
print("pq_signature_certs:", len(pq_sig))
for r in err:
    print("ERR", r["domain"], r["error"][:80])
