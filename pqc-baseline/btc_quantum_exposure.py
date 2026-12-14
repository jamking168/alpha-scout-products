#!/usr/bin/env python3
"""btc_quantum_exposure.py — 比特币 UTXO 的「公钥已暴露」判定（只读、零成本、可复现）

背景（2026-12-07/08）：10 名开发者提出 P-521 + SHRINCS 的后量子输出类型草案；
12-09 Blockchain Association 83 家签署「发布后量子路线图」联名信；Coinbase 说 1 月前把
托管 BTC 迁到抗量子地址。真正的问题不是「量子计算机什么时候来」，而是：
**你现在的 UTXO，公钥是不是早就暴露在链上了**——暴露了，迁移才有意义；没暴露，等标准即可。

判据（按输出脚本类型，逐字节解码，不猜）：
  P2PK   (0x21 <33B> 0xac 或 0x41 <65B> 0xac) → 公钥直接写在链上   → HIGH
  P2TR   (0x51 0x20 <32B>)                     → 输出键就是公钥       → HIGH
  P2PKH/P2WPKH                                  → 静止时不暴露；**花过一次之后**公钥公开，
                                                  同地址剩余余额继续暴露 → 用 spent 计数判
  P2SH/P2WSH                                    → 脚本哈希，未花费前不可判 → UNKNOWN
  OP_RETURN / 裸多签 / 其他                      → 按实际类型标注

数据源：blockstream.info 公共 API（Esplora），无需 key。只读，不广播、不签名、不连钱包。
用法：
  python3 btc_quantum_exposure.py --block tip --txs 25            # 最近一个区块 25 笔交易的输出类型分布
  python3 btc_quantum_exposure.py --addresses 1A1zP1...,bc1p...   # 地址级体检
  python3 btc_quantum_exposure.py --block 800000 --txs 10 --json out.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
import urllib.error

API = "https://blockstream.info/api"
UA = "alpha-scout-btc-quantum/1.0 (research; read-only)"


def get(url: str, timeout: int = 25):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read(2_000_000).decode())
    except urllib.error.HTTPError as e:
        return {"_error": f"HTTP {e.code}", "_url": url}
    except Exception as e:  # noqa: BLE001
        return {"_error": repr(e), "_url": url}


# ---------- 地址类型（按编码判定，输出长度做校验） ----------
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58decode(s: str):
    n = 0
    for ch in s:
        n = n * 58 + B58.index(ch)
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    pad = len(s) - len(s.lstrip("1"))
    raw = b"\x00" * pad + raw
    if len(raw) != 25:
        return None
    body, chk = raw[:-4], raw[-4:]
    import hashlib
    if hashlib.sha256(hashlib.sha256(body).digest()).digest()[:4] != chk:
        return None
    return body[0], body[1:21]


def address_type(addr: str) -> tuple[str, str]:
    """返回 (类型, 说明)。判定不了就 ('UNKNOWN', 原因)，不猜。"""
    a = addr.strip()
    if a.startswith("bc1"):
        low = a.lower()
        if low.startswith("bc1p"):
            return "P2TR", "bech32m v1（输出键=公钥，链上已暴露）"
        if low.startswith("bc1q"):
            hrp_body = low[4:]
            if len(hrp_body) == 38:
                return "P2WPKH", "bech32 v0 / 20 字节"
            if len(hrp_body) == 58:
                return "P2WSH", "bech32 v0 / 32 字节"
            return "UNKNOWN", "bech32 v0 长度不识别"
        return "UNKNOWN", "bech32 前缀不识别"
    d = b58decode(a)
    if not d:
        return "UNKNOWN", "base58 校验失败或长度不对"
    ver, _h = d
    if ver == 0x00:
        return "P2PKH", "base58 v0 / hash160"
    if ver == 0x05:
        return "P2SH", "base58 v5 / script hash"
    return "UNKNOWN", f"base58 版本 {ver:#x} 不识别"


# ---------- 输出脚本类型 ----------
def script_type(spk_hex: str) -> str:
    try:
        b = bytes.fromhex(spk_hex or "")
    except ValueError:
        return "UNPARSEABLE"
    n = len(b)
    if n >= 1 and b[0] == 0x6A:
        return "OP_RETURN"
    if n == 25 and b[0] == 0x76 and b[1] == 0xA9 and b[2] == 0x14 and b[23] == 0x88 and b[24] == 0xAC:
        return "P2PKH"
    if n == 23 and b[0] == 0xA9 and b[1] == 0x14 and b[22] == 0x87:
        return "P2SH"
    if n == 22 and b[0] == 0x00 and b[1] == 0x14:
        return "P2WPKH"
    if n == 34 and b[0] == 0x00 and b[1] == 0x20:
        return "P2WSH"
    if n == 34 and b[0] == 0x51 and b[1] == 0x20:
        return "P2TR"
    if n == 35 and b[0] == 0x21 and b[34] == 0xAC:
        return "P2PK"
    if n == 67 and b[0] == 0x41 and b[66] == 0xAC:
        return "P2PK"
    if n >= 3 and b[-1] == 0xAE and 0x51 <= b[0] <= 0x60:
        return "BARE_MULTISIG"
    if n == 0:
        return "EMPTY"
    return "OTHER"


EXPOSURE = {
    "P2PK": ("HIGH", "公钥逐字节写在链上，任何有 CRQC 的人可直接推私钥"),
    "P2TR": ("HIGH", "Taproot 输出键即（调整后的）公钥，链上已暴露"),
    "P2PKH": ("CONDITIONAL", "静止不暴露；该地址花出过就暴露，且同地址剩余余额继续暴露"),
    "P2WPKH": ("CONDITIONAL", "同上（segwit v0 单签）"),
    "P2SH": ("UNKNOWN", "脚本哈希，未花费前判不出内含公钥"),
    "P2WSH": ("UNKNOWN", "同上"),
    "OP_RETURN": ("N/A", "不可花费数据载体"),
    "BARE_MULTISIG": ("HIGH", "裸多签脚本里公钥明文可见"),
    "OTHER": ("UNKNOWN", "未识别脚本，不猜"),
    "EMPTY": ("N/A", ""),
    "UNPARSEABLE": ("UNKNOWN", "脚本 hex 无法解析（数据源字段异常）"),
}


def get_text(url: str, timeout: int = 25):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(2000).decode().strip()
    except urllib.error.HTTPError as e:
        return f"!HTTP {e.code}"
    except Exception as e:  # noqa: BLE001
        return f"!{e!r}"


def block_tx_sample(block_ref: str, want: int) -> dict:
    if block_ref in ("tip", "latest"):
        bh = get_text(f"{API}/blocks/tip/hash")
    else:
        bh = get_text(f"{API}/block-height/{block_ref}")
    if bh.startswith("!") or len(bh) != 64:
        return {"_error": f"取区块哈希失败: {bh[:80]}"}
    txs = get(f"{API}/block/{bh}/txs/0")
    if isinstance(txs, dict):
        return {"_error": "取区块交易失败", "detail": txs}
    rows = []
    counts, values = {}, {}
    for tx in txs[:want]:
        for i, v in enumerate(tx.get("vout", [])):
            st = script_type(v.get("scriptpubkey", ""))
            exp, why = EXPOSURE.get(st, ("UNKNOWN", ""))
            val = v.get("value") or 0
            counts[st] = counts.get(st, 0) + 1
            values[st] = values.get(st, 0) + val
            rows.append({"txid": tx.get("txid"), "vout": i, "type": st,
                         "exposure": exp, "value_sat": val,
                         "address": v.get("scriptpubkey_address")})
    total_sat = sum(values.values()) or 1
    dist = [{"type": k, "outputs": counts[k], "value_btc": round(values[k] / 1e8, 8),
             "value_share_pct": round(values[k] * 100.0 / total_sat, 3),
             "exposure": EXPOSURE.get(k, ("UNKNOWN", ""))[0]}
            for k in sorted(counts, key=lambda x: -values[x])]
    exposed_sat = sum(values[k] for k in values if EXPOSURE.get(k, ("UNKNOWN",))[0] == "HIGH")
    meta = get(f"{API}/block/{bh}")
    height = meta.get("height") if isinstance(meta, dict) and "_error" not in meta else None
    return {"block_hash": bh, "block_height": height,
            "txs_sampled": len(txs[:want]), "outputs": len(rows),
            "value_btc_sampled": round(total_sat / 1e8, 8),
            "high_exposure_value_btc": round(exposed_sat / 1e8, 8),
            "high_exposure_value_share_pct": round(exposed_sat * 100.0 / total_sat, 3),
            "distribution": dist, "rows": rows}


def audit_address(addr: str) -> dict:
    atype, anote = address_type(addr)
    st = get(f"{API}/address/{addr}")
    if not isinstance(st, dict) or "_error" in st:
        return {"address": addr, "address_type": atype, "note": anote, "_error": st}
    st = dict(st)
    cs = st.get("chain_stats", {})
    spent = cs.get("spent_txo_count", 0)
    funded = cs.get("funded_txo_count", 0)
    bal = cs.get("funded_txo_sum", 0) - cs.get("spent_txo_sum", 0)
    reused = funded > 1
    if atype in ("P2PKH", "P2WPKH"):
        if spent > 0 and bal > 0:
            risk, why = "HIGH", "已花出过（公钥已上链）且仍有余额：同地址剩余 UTXO 对 CRQC 暴露"
        elif spent > 0:
            risk, why = "CLEARED", "已花完；当前无余额可被夺取（历史隐私泄露另算）"
        else:
            risk, why = "LOW", "从未花出 → 公钥未上链；等标准即可"
    elif atype == "P2TR":
        risk, why = ("HIGH" if bal > 0 else "CLEARED"), "P2TR 输出键即公钥（有余额即暴露）"
    elif atype in ("P2SH", "P2WSH"):
        risk, why = ("UNKNOWN" if bal > 0 else "CLEARED"), "未花费前无法从脚本哈希判出内含公钥"
    else:
        risk, why = "UNKNOWN", anote
    return {"address": addr, "address_type": atype, "note": anote,
            "balance_btc": round(bal / 1e8, 8),
            "received_outputs": funded, "spent_outputs": spent,
            "address_reused": reused, "quantum_exposure": risk, "reason": why}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--block", default=None, help="区块高度或 tip")
    ap.add_argument("--txs", type=int, default=25)
    ap.add_argument("--addresses", default=None)
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    out = {"mode": [], "ts_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    rc = 0
    if a.block:
        out["mode"].append("block")
        out["block"] = block_tx_sample(a.block, a.txs)
    if a.addresses:
        out["mode"].append("address")
        out["addresses"] = [audit_address(x.strip()) for x in a.addresses.split(",") if x.strip()]
    if not out["mode"]:
        print("给 --block 或 --addresses", file=sys.stderr)
        return 2
    txt = json.dumps(out, ensure_ascii=False, indent=1)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            f.write(txt)
        print("wrote", a.json)
    print(txt)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
