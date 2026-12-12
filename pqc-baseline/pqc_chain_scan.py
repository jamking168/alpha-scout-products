#!/usr/bin/env python3
"""pqc_chain_scan.py — 证书链级 P-256 盘点（只读、零成本、可复现）

判据（Google Chrome 安全团队 2026-12-03 公告，2026-12-11 更新）：
  2027-03-15 起，Chrome 停止信任「链上**任意一张 CA 证书**使用 ECDSA P-256」的公共 TLS 证书。
  · 只看 CA 证书（Basic Constraints: CA:TRUE）；叶证书是 P-256 **不在**该规则里。
  · 只影响公共信任链，不涉私有 PKI。
  · Chrome 自己说 >99% 受影响证书会在截止日前自然到期 —— 真正的付费面是「不会自愈的长尾」
    （pinning / 固件内打包 / 手工内网 CA / ACME 客户端锁链 / 超长期证书）。

口径纪律：
  · 本工具只做**只读 TLS 握手 + 读证书字段**，不抓页面、不探测漏洞、不做评级。
  · 链不完整（服务端没下发中间证书）时只能看见发了的部分 —— 行里 chain_len 会体现，
    结论写「链上可见部分」，不推断缺失的中间证书。
  · 覆盖与错误必须一起报：requested / scanned / error 分类，缺一条就不当覆盖率 100%。

用法：
  python3 pqc_chain_scan.py --domains-file top-1000.txt --json-out out.json --csv-out out.csv
  python3 pqc_chain_scan.py --domains a.com,b.com
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
import time

P256_CURVES = ("prime256v1", "secp256r1", "P-256")
CERT_SPLIT = re.compile(r"\n(?=Certificate:)")
# Chrome root program 的硬截止：2027-03-15 起不信任这类证书
DEADLINE = (2027, 3, 15)
_MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}


def not_after_ymd(s: str):
    """把 `Mar  1 00:00:00 2029 GMT` 解成 (2029, 3, 1)；解不出返回 None（不当成没过期）。"""
    m = re.search(r"([A-Z][a-z]{2})\s+(\d{1,2})\s+[\d:]+\s+(\d{4})", s or "")
    if not m or m.group(1) not in _MONTHS:
        return None
    return int(m.group(3)), _MONTHS[m.group(1)], int(m.group(2))


def parse_chain_text(text: str) -> list[dict]:
    """把 `openssl pkcs7 -print_certs -text` 的输出拆成每张证书的字段。

    只取判定需要的字段：subject / issuer / 是否 CA / 公钥算法 / 曲线 / 到期日。
    解析不到的字段留空 —— 空不等于 False，调用方要能区分。
    注：pkcs7 -text 的字段是缩进的「Subject:」/「Issuer:」，
    不是 PEM 那种「subject=」——按后者解析会一行都拿不到（2026-12-13 实测踩过）。
    """
    certs = []
    for block in CERT_SPLIT.split(text or ""):
        if "Subject Public Key Info" not in block:
            continue
        c = {"subject": "", "issuer": "", "is_ca": None, "key_alg": "", "curve": "", "not_after": ""}
        m = re.search(r"\n\s+Subject:\s*(.+)", block)
        if m:
            c["subject"] = m.group(1).strip()[:160]
        m = re.search(r"\n\s+Issuer:\s*(.+)", block)
        if m:
            c["issuer"] = m.group(1).strip()[:160]
        m = re.search(r"Not After\s*:\s*(.+)", block)
        if m:
            c["not_after"] = m.group(1).strip()
        m = re.search(r"Public Key Algorithm:\s*(\S+)", block)
        if m:
            c["key_alg"] = m.group(1)
        m = re.search(r"ASN1 OID:\s*(\S+)", block)
        if m:
            c["curve"] = m.group(1)
        else:
            m = re.search(r"NIST CURVE:\s*(\S+)", block)  # OpenSSL 3.x 的另一种写法
            if m:
                c["curve"] = m.group(1)
        # Basic Constraints 可能写成 "CA:TRUE" 或分两行；只认带 CA:TRUE 的扩展块
        if re.search(r"Basic Constraints:\s*critical", block) or "Basic Constraints" in block:
            c["is_ca"] = bool(re.search(r"\bCA:TRUE\b", block))
        certs.append(c)
    return certs


def is_p256_ca(cert: dict) -> bool:
    return (cert.get("is_ca") is True
            and cert.get("key_alg") == "id-ecPublicKey"
            and cert.get("curve") in P256_CURVES)


def classify(certs: list[dict]) -> tuple[str, list[dict]]:
    """返回 (verdict, offenders)。只有 CA 证书使用 P-256 才算 AFFECTED。"""
    bad = [c for c in certs if is_p256_ca(c)]
    return ("AFFECTED" if bad else "SAFE"), bad


def _run(cmd, timeout, stdin=None):
    return subprocess.run(cmd, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def chain_text_from_pem(pem: str, timeout: int) -> str:
    """一张进程读完链上全部证书的文本：crl2pkcs7 | pkcs7 -print_certs -text。"""
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as f:
        f.write(pem + "\n")
        path = f.name
    try:
        p7 = _run(["openssl", "crl2pkcs7", "-nocrl", "-certfile", path], timeout)
        if not p7.stdout:
            return ""
        pr = _run(["openssl", "pkcs7", "-print_certs", "-text", "-noout"], timeout,
                  stdin=p7.stdout)
        return pr.stdout.decode("utf-8", "replace")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def scan_host(host: str, timeout: int = 15) -> dict:
    row = {"domain": host, "status": "ERROR", "chain_len": 0, "ca_p256_count": 0,
           "offender_subject": "", "offender_issuer": "", "offender_not_after": "",
           "leaf_key": "", "leaf_curve": "", "leaf_not_after": "", "error": ""}
    try:
        p = _run(["openssl", "s_client", "-connect", f"{host}:443", "-servername", host,
                  "-showcerts"], timeout, stdin=b"")
    except subprocess.TimeoutExpired:
        row["error"] = "TIMEOUT"
        return row
    except Exception as e:  # DNS 失败、openssl 缺失等
        row["error"] = f"{type(e).__name__}"
        return row
    out = p.stdout.decode("utf-8", "replace")
    blocks = re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", out, re.S)
    if not blocks:
        err = p.stderr.decode("utf-8", "replace").strip().splitlines()
        row["error"] = (err[-1][:100] if err else "NO_CHAIN")
        return row
    try:
        text = chain_text_from_pem("\n".join(blocks), timeout)
    except subprocess.TimeoutExpired:
        row["error"] = "X509_TIMEOUT"
        return row
    certs = parse_chain_text(text)
    if not certs:  # 解析失败绝不默认 SAFE
        row["error"] = "PARSE_FAIL"
        return row
    verdict, bad = classify(certs)
    row["status"] = verdict
    row["chain_len"] = len(certs)
    row["ca_p256_count"] = len(bad)
    leaf = certs[0]
    row["leaf_key"] = leaf.get("key_alg", "")
    row["leaf_curve"] = leaf.get("curve", "")
    row["leaf_not_after"] = leaf.get("not_after", "")
    if bad:
        row["offender_subject"] = bad[0].get("subject", "")
        row["offender_issuer"] = bad[0].get("issuer", "")
        row["offender_not_after"] = bad[0].get("not_after", "")
    return row


def aggregate(rows: list[dict], requested: int) -> dict:
    ok = [r for r in rows if r["status"] in ("AFFECTED", "SAFE")]
    aff = [r for r in ok if r["status"] == "AFFECTED"]
    errs = {}
    for r in rows:
        if r["status"] == "ERROR":
            errs[r["error"]] = errs.get(r["error"], 0) + 1
    by_ca = {}
    for r in aff:
        key = r["offender_subject"] or "(unknown)"
        by_ca[key] = by_ca.get(key, 0) + 1
    by_expiry = {}
    for r in aff:
        m = re.search(r"(\d{4})", r["offender_not_after"] or "")
        by_expiry[m.group(1) if m else "unknown"] = by_expiry.get(m.group(1) if m else "unknown", 0) + 1
    leaf_p256 = sum(1 for r in ok if r["leaf_curve"] in P256_CURVES)
    # 「会不会自愈」：受影响站点的**叶证书**在截止日前到期 → 续期时有机会换掉 CA 链
    before = after = unknown = 0
    for r in aff:
        ymd = not_after_ymd(r.get("leaf_not_after", ""))
        if ymd is None:
            unknown += 1
        elif ymd < DEADLINE:
            before += 1
        else:
            after += 1
    return {
        "requested": requested,
        "scanned": len(rows),
        "reachable": len(ok),
        "affected": len(aff),
        "safe": len(ok) - len(aff),
        "error": len(rows) - len(ok),
        "affected_pct_of_reachable": round(100.0 * len(aff) / len(ok), 2) if ok else None,
        "leaf_p256": leaf_p256,
        "affected_leaf_expires_before_deadline": before,
        "affected_leaf_expires_after_deadline": after,
        "affected_leaf_expiry_unknown": unknown,
        "by_offending_ca": dict(sorted(by_ca.items(), key=lambda kv: -kv[1])),
        "affected_by_offender_expiry_year": dict(sorted(by_expiry.items())),
        "errors": dict(sorted(errs.items(), key=lambda kv: -kv[1])),
        "coverage_ok": len(rows) == requested,
    }


def load_domains(path: str, limit: int | None = None) -> list[str]:
    hosts = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            # Tranco 的 CSV 是 rank,domain；也接受纯域名一行
            host = line.split(",")[-1].strip().lower()
            if host and " " not in host:
                hosts.append(host)
    if limit:
        hosts = hosts[:limit]
    return hosts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--domains", help="逗号分隔域名（与 --domains-file 二选一）")
    ap.add_argument("--domains-file", help="每行一个域名，或 Tranco 的 rank,domain")
    ap.add_argument("--limit", type=int, default=0, help="只扫前 N 个（0=全部）")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--timeout", type=int, default=15)
    ap.add_argument("--json-out")
    ap.add_argument("--csv-out")
    ap.add_argument("--from-csv", help="从已有 CSV 重算汇总（不重新扫网）")
    args = ap.parse_args()

    hosts: list[str] = []
    rows: list[dict] = []
    requested = 0
    t0 = time.time()
    if args.from_csv:
        # 从已有 CSV 重算汇总（不重新扫网）：改了口径或加指标时用这个，避免重复打真实站点
        with open(args.from_csv, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            for k in ("chain_len", "ca_p256_count"):
                try:
                    r[k] = int(r[k])
                except (TypeError, ValueError):
                    r[k] = 0
        requested = len(rows)
        source = args.from_csv
        t0 = time.time()
    elif args.domains_file:
        hosts = load_domains(args.domains_file, args.limit or None)
        source = args.domains_file
    elif args.domains:
        hosts = [d.strip().lower() for d in args.domains.split(",") if d.strip()]
        source = "--domains"
    else:
        ap.error("需要 --domains / --domains-file / --from-csv 三者之一")

    if not args.from_csv:
        t0 = time.time()
        rows = []
        with cf.ThreadPoolExecutor(max_workers=args.workers) as ex:
            for r in ex.map(lambda h: scan_host(h, args.timeout), hosts):
                rows.append(r)
        requested = len(hosts)
    rows.sort(key=lambda r: (r["status"] != "AFFECTED", r["status"] != "SAFE", r["domain"]))

    agg = aggregate(rows, requested)
    result = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "basis": "Chrome root program: 2027-03-15 起不信任链上含 ECDSA P-256 CA 证书的公共 TLS 证书",
        "source_domains": source,
        "elapsed_s": round(time.time() - t0, 1),
        "summary": agg,
        "rows": rows,
    }

    print(f"P-256 链扫描 {result['generated_at']}｜目标 {agg['requested']}｜可达 {agg['reachable']}"
          f"｜受影响 {agg['affected']}（{agg['affected_pct_of_reachable']}%）｜错误 {agg['error']}"
          f"｜耗时 {result['elapsed_s']}s")
    if not agg["coverage_ok"]:
        print(f"⚠ 覆盖不完整：scanned {agg['scanned']} != requested {agg['requested']}")
    if agg["errors"]:
        print("错误分类:", agg["errors"])
    if agg["by_offending_ca"]:
        print("受影响证书的 CA 分布:")
        for k, v in list(agg["by_offending_ca"].items())[:10]:
            print(f"  {v:5d}  {k}")

    if args.json_out:
        os.makedirs(os.path.dirname(args.json_out) or ".", exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1)
        print("wrote", args.json_out)
    if args.csv_out:
        os.makedirs(os.path.dirname(args.csv_out) or ".", exist_ok=True)
        with open(args.csv_out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        print("wrote", args.csv_out)
    return 0 if agg["reachable"] else 1


if __name__ == "__main__":
    sys.exit(main())
