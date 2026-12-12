#!/usr/bin/env python3
"""yield_map.db：按天算中位 APY、与 EFFR 的溢价，并找「APY 升 + TVL 降 >15%」的池。"""
import sqlite3
import statistics

DB = "/home/jam/.hermes/profiles/alpha-scout/state/yield_map.db"
EFFR = {"2026-12-06": 3.89, "2026-12-07": 3.89, "2026-12-08": 3.89, "2026-12-09": 3.89,
        "2026-12-10": 4.14}  # 全部取自 NY Fed 官方 API（12-10 为最新已发布值）
EFFR_LAST = 4.14  # 12-11 起 NY Fed 尚未发布，按 12-10 官方值顺延（不是猜测值：有更新时须重取）

con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)
cur = con.cursor()
days = [r[0] for r in cur.execute("SELECT DISTINCT day FROM snapshot ORDER BY day")]
print("快照天数:", len(days), days[0], "→", days[-1])
prev = None
for d in days:
    rows = list(cur.execute(
        "SELECT project, chain, symbol, tvl, apy, apy_base FROM snapshot WHERE day=?", (d,)))
    apys = [r[4] for r in rows if r[4] is not None]
    med = statistics.median(apys) if apys else None
    effr = EFFR.get(d, EFFR_LAST)
    prem = round(med - effr, 2) if med else None
    print("%s pools=%3d median_apy=%.2f%% EFFR=%s premium=%s pp" %
          (d, len(rows), med, effr, prem))
    prev = rows

# 最近两天做池级漂移
if len(days) >= 2:
    d0, d1 = days[-2], days[-1]
    a = {(r[0], r[1]): (r[2], r[3]) for r in cur.execute(
        "SELECT project, chain, tvl, apy FROM snapshot WHERE day=?", (d0,))}
    b = {(r[0], r[1]): (r[2], r[3]) for r in cur.execute(
        "SELECT project, chain, tvl, apy FROM snapshot WHERE day=?", (d1,))}
    flagged = []
    for k in set(a) & set(b):
        tvl0, apy0 = a[k]
        tvl1, apy1 = b[k]
        if not tvl0 or tvl0 <= 0 or apy0 is None or apy1 is None:
            continue
        dtvl = (tvl1 - tvl0) / tvl0 * 100
        dapy = apy1 - apy0
        if dtvl < -15 and dapy > 0:
            flagged.append((k, round(dapy, 2), round(dtvl, 1)))
    print("池级「APY 升 + TVL 降>15%%」命中: %d" % len(flagged))
    for k, da, dt in flagged[:5]:
        print("  ", k, "APY %+0.2fpp TVL %+0.1f%%" % (da, dt))
con.close()
