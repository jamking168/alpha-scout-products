#!/usr/bin/env python3
"""shrincs_fee_check.py — SHRINCS 后量子签名的「迁移账单」只读估算器（零成本、可复现）

背景（2026-12-23 Delving Bitcoin 帖《How much of the UTXO set could pay for its own
SHRINCS spend?》，作者 Faycal）：SHRINCS 是**研究提案**里的后量子签名方案（开发者目标
2027-01 才起草正式提案）。作者按 5,777 B 的 stateless 签名、换算 1,562 vB/输入，用
快照 block 978,959（161,904,457 个输出）算了一笔账：
  · 参考费率 1.94 sat/vB 下，花掉一个 UTXO 要 3,031 sats（≈$1.4，按 $46k/BTC）
  · 「1% 预算」口径下（这次迁移花的钱 ≤ 该 UTXO 面值的 1%），只有 11–24% 的输出过得去
  · 中位输出 ≤4,903 sats → 1% 预算只够 25 vB，连剥离签名后 94 字节的空壳都付不起

口径纪律（写对外文字必须带上，别踩）：
  1. 1.94 sat/vB、1% 预算、「60 天里至少 54 天付得起」**全是作者自选假设**，不是网络标准，
     也不是任何已生效的协议参数。
  2. SHRINCS 还是纸面方案；写成「2027 年就得换签名」是误报。
  3. 「中位数付不起」是**按个花**；整钱包一次性合并扫可以摊薄 —— 两个结论同时成立，
     只报前一半会被懂行的人当场反驳。
  4. 这是按当前费率定价的帐，不是历史实付重现；第一次往 SHRINCS 地址搬家仍按旧签名付费。

数据源：mempool.space 公共 API（只读，无需 key）。不收私钥、不签名、不广播。
用法：
  python3 shrincs_fee_check.py --address 12c6DSiU4Rq3P4ZxziKxzrL5LmMBrzjrJX
  python3 shrincs_fee_check.py --address bc1q... --budget-pct 1 --json-out out.json
  python3 shrincs_fee_check.py --utxo-file tests/fixtures/shrincs_utxos.json --fee-rate 3
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import urllib.error
import urllib.request

MEMPOOL = "https://mempool.space/api"
UA = "alpha-scout-shrincs-fee/1.0 (research; read-only)"

# 原帖四种签名体量（vbytes/输入）——只报最大的那个会误导
VARIANTS = {
    "stateless": 1562,        # 5,777 B 签名，无状态（原帖主表）
    "mixed_layers": 1400,     # 5,131 B，安全分析未完成
    "assumed_1500B": 492,     # 假设 1,500 B
    "stateful_min": 254,      # 548 B，最短 stateful（要求可靠状态，从旧备份恢复会失效）
}
DEFAULT_VARIANT = "stateless"
DEFAULT_BUDGET_PCT = 1.0       # 「迁移费 ≤ 该 UTXO 面值 1%」的作者口径
DEFAULT_REF_RATE = 1.94        # 原帖参考费率（60 个 UTC 日里第 54 便宜的一天）


def get_json(url: str, timeout: int = 25):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read(4_000_000).decode())
    except urllib.error.HTTPError as e:
        return {"_error": "HTTP %d" % e.code, "_url": url}
    except Exception as e:  # noqa: BLE001
        return {"_error": repr(e), "_url": url}


def fetch_utxos(address: str):
    """返回 (utxos, error)。utxos = [{'value': sats}, ...]；失败返回 (None, 原因)。"""
    d = get_json("%s/address/%s/utxo" % (MEMPOOL, address))
    if isinstance(d, dict) and d.get("_error"):
        return None, d["_error"]
    if not isinstance(d, list):
        return None, "unexpected response"
    out = []
    for u in d:
        v = u.get("value")
        if not isinstance(v, int) or v <= 0:
            return None, "bad utxo entry"
        out.append({"value": v,
                    "txid": (u.get("txid") or "")[:16],
                    "vout": u.get("vout")})
    return out, None


def fetch_fees():
    """返回 (fees, error)。fees = {'fastest': n, 'halfHour': n, 'hour': n, ...} sat/vB。"""
    d = get_json("%s/v1/fees/recommended" % MEMPOOL)
    if isinstance(d, dict) and d.get("_error"):
        return None, d["_error"]
    if not isinstance(d, dict):
        return None, "unexpected response"
    out = {}
    for k in ("fastestFee", "halfHourFee", "hourFee", "economyFee", "minimumFee"):
        v = d.get(k)
        if isinstance(v, (int, float)) and v > 0:
            out[k] = v
    if not out:
        return None, "no fee fields"
    return out, None


def analyze(values, rate_satvb: float, vbytes: int = VARIANTS[DEFAULT_VARIANT],
            budget_pct: float = DEFAULT_BUDGET_PCT):
    """纯函数：给一串 UTXO 面值（sats）+ 费率，算「1% 预算」账。

    返回 dict。values 为空 → 抛 ValueError（不返回一堆 0 假装有数据）。
    """
    vals = [int(v) for v in values if int(v) > 0]
    if not vals:
        raise ValueError("no utxo values")
    n = len(vals)
    total = sum(vals)
    srt = sorted(vals)
    # 中位取 nearest-rank（srt[n//2]）：与 12-24 memo 的 4,964 口径一致；
    # statistics.median 对偶数个样本取两中位数平均（这里会得 4,719），两个数都写出来免得对不上。
    median_nr = srt[n // 2]
    median_avg = int(round(statistics.median(srt)))
    cost = vbytes * float(rate_satvb)                     # 每输入迁移费（sats）
    budget_frac = budget_pct / 100.0
    pass_n = sum(1 for v in vals if cost <= v * budget_frac)
    # 合并一次扫：N 个输入 × 同一个每输入成本（原帖口径：1,077,780 sats/230 输入 @3 sat/vB）
    sweep_cost = cost * n
    return {
        "n_utxos": n,
        "total_sats": total,
        "median_sats": median_nr,
        "median_sats_avg_of_two": median_avg,
        "min_sats": min(vals),
        "max_sats": max(vals),
        "fee_rate_satvb": float(rate_satvb),
        "vbytes_per_input": vbytes,
        "cost_per_utxo_sats": round(cost, 1),
        "budget_pct": budget_pct,
        "min_value_to_pass_sats": int(round(cost / budget_frac)) if budget_frac else None,
        "pass_count": pass_n,
        "fail_count": n - pass_n,
        "fail_pct": round(100.0 * (n - pass_n) / n, 1),
        "sweep_cost_sats": int(round(sweep_cost)),
        "sweep_cost_pct_of_total": round(100.0 * sweep_cost / total, 3) if total else None,
    }


def render(address: str, a: dict, fees: dict | None, variant: str):
    lines = []
    lines.append("SHRINCS 迁移账单估算（只读；SHRINCS 仍是研究提案）")
    lines.append("地址: %s" % address)
    lines.append("UTXO: %d 个 / 合计 %s sats（%.8f BTC）" % (
        a["n_utxos"], format(a["total_sats"], ","), a["total_sats"] / 1e8))
    lines.append("面值: 中位 %s / 最小 %s / 最大 %s sats" % (
        format(a["median_sats"], ","), format(a["min_sats"], ","), format(a["max_sats"], ",")))
    lines.append("签名体量: %s = %d vB/输入；预算口径 %.1f%%" % (
        variant, a["vbytes_per_input"], a["budget_pct"]))
    lines.append("")
    lines.append("按 %.2f sat/vB：每 UTXO 迁移费 %s sats；过 %s 的线要面值 ≥ %s sats" % (
        a["fee_rate_satvb"], format(int(a["cost_per_utxo_sats"]), ","), 
        ("%.1f%%" % a["budget_pct"]), format(a["min_value_to_pass_sats"] or 0, ",")))
    lines.append("  · 过不了 %s 预算: %d / %d（%.1f%%）" % (
        ("%.1f%%" % a["budget_pct"]), a["fail_count"], a["n_utxos"], a["fail_pct"]))
    lines.append("  · 整钱包一次合并扫: %s sats = 总值的 %.3f%%（按个算失败 ≠ 合并扫也失败）" % (
        format(a["sweep_cost_sats"], ","), a["sweep_cost_pct_of_total"] or 0.0))
    if fees:
        lines.append("")
        lines.append("mempool.space 当前推荐费率（sat/vB）: " + " / ".join(
            "%s=%s" % (k, v) for k, v in fees.items()))
    lines.append("")
    lines.append("注意: 1% 预算与费率是原帖自选假设，不是协议参数；SHRINCS 目标 2027-01 才起草提案；")
    lines.append("     第一次把币搬进 SHRINCS 地址仍按旧签名付费；本工具不构成投资建议。")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="SHRINCS 迁移手续费只读估算器")
    ap.add_argument("--address", help="BTC 地址（只查 UTXO，不收私钥/xpub）")
    ap.add_argument("--utxo-file", help="离线用：JSON 文件，[{'value': sats}, ...] 或 {'utxos': [...]}")
    ap.add_argument("--fee-rate", type=float,
                    help="sat/vB；不给就取 mempool.space halfHourFee")
    ap.add_argument("--budget-pct", type=float, default=DEFAULT_BUDGET_PCT)
    ap.add_argument("--variant", choices=sorted(VARIANTS), default=DEFAULT_VARIANT)
    ap.add_argument("--json-out", help="把结果写成 JSON")
    args = ap.parse_args(argv)

    if not args.address and not args.utxo_file:
        ap.error("--address 或 --utxo-file 至少给一个")

    fees, fee_err = (None, None)
    utxos, err = None, None
    if args.utxo_file:
        try:
            with open(args.utxo_file, encoding="utf-8") as f:
                raw = json.load(f)
            seq = raw.get("utxos") if isinstance(raw, dict) else raw
            utxos = [{"value": int(u["value"])} for u in seq]
        except Exception as e:  # noqa: BLE001
            print("读 --utxo-file 失败: %r" % (e,), file=sys.stderr)
            return 2
    else:
        utxos, err = fetch_utxos(args.address)
        if err:
            print("读 UTXO 失败: %s（地址 %s）" % (err, args.address), file=sys.stderr)
            return 2

    if args.fee_rate:
        rate = float(args.fee_rate)
    else:
        fees, fee_err = fetch_fees()
        if fee_err:
            print("读费率失败: %s（可用 --fee-rate 指定）" % fee_err, file=sys.stderr)
            return 2
        rate = float(fees.get("halfHourFee") or fees.get("hourFee") or
                     fees.get("fastestFee") or DEFAULT_REF_RATE)

    if not utxos:
        print("该地址当前没有 UTXO（余额 0 或未花费输出为空）—— 没什么可算的。", file=sys.stderr)
        return 3

    a = analyze([u["value"] for u in utxos], rate, VARIANTS[args.variant], args.budget_pct)
    print(render(args.address or ("(offline) " + str(args.utxo_file)), a, fees, args.variant))

    if args.json_out:
        out = {"address": args.address, "variant": args.variant, "analysis": a,
               "fees_recommended": fees, "fee_err": fee_err,
               "source": "mempool.space (read-only)",
               "note": "SHRINCS is a research proposal; 1% budget and fee rate are author assumptions"}
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
