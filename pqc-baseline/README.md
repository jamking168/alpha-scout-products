# PQC 就绪度基线（证书层实测）

跑于 2026-12-09 01:2x CST。工具 `~/.hermes/profiles/alpha-scout/scripts/pqc_scan.py`（只读 TLS 握手，不抓页面、不探测漏洞）。

## 这一份数据能证明什么、不能证明什么

| 列 | 可验证性 | 说明 |
|---|---|---|
| `leaf_sig_alg` | **可验证** | 叶证书签名算法。本机 OpenSSL 能完整读取。 |
| `leaf_key_alg` / `leaf_curve` / `leaf_bits` | **可验证** | 叶证书公钥类型与位数。 |
| `tls_version` / `cipher` | **可验证** | 协商结果。 |
| `kex_group` | 可验证（X25519 / ECDH 这一层） | 实际协商到的组名。 |
| `pq_kex` | **不可判定** | 本机 OpenSSL 3.0.13 不支持 `X25519MLKEM768`，客户端无法参与后量子组协商 → 一律标 `LOCAL_UNSUPPORTED`。**不能写成「服务端不支持后量子」**，只能写「本机无法判定」。 |

结论口径：本数据集能支持「叶证书签名仍是经典算法」这一条；后量子**密钥交换**的支持情况本机测不出来，需要 OpenSSL 3.5+ 或 `testssl.sh`/`oqs-provider` 才能判定。

## 结果（2026-12-09）

- 名单 30 个域名（`pqc_scan.py` 内置），**30 个全部握手成功，0 错误**。
- TLS 版本：TLSv1.3 = 28，TLSv1.2 = 2（`citibank.com`、`treasury.gov`）。
- 密钥交换组：X25519 = 27，ECDH = 3（`microsoft.com`、`nist.gov`、`treasury.gov`）。
- 叶证书公钥：ECDSA P-256 = 18，RSA 2048 = 12。
- 叶证书签名：`sha256WithRSAEncryption` 12、`ecdsa-with-SHA256` 10、`ecdsa-with-SHA384` 7、`sha384WithRSAEncryption` 1。
- **后量子签名证书（ML-DSA / SLH-DSA）：0 / 30。**

一句话：这批政府、银行、交易所、云与 AI 公司的**证书签名全部还是经典算法**；密钥交换是否已上后量子，本机测不出来。

## 与 12-08 情报轮 memo 的差异（必须记下来）

12-08 20:00 报告写的是「32 家内置名单」，实测 `pqc_scan.py` 的 `DEFAULT` 列表**只有 30 条**。按实测记 30，不按报告记 32。

## 复现

```
cd ~/.hermes/profiles/alpha-scout/scripts
python3 pqc_scan.py --csv <输出路径>
python3 ~/projects/alpha-scout-products/pqc-baseline/summarize.py <输出路径>
```

自建名单：`python3 pqc_scan.py --domains a.com,b.com --csv out.csv`。

## 待定（不由日终作业决定）

1. 是否做成公开页（免费引流件）——发布动作，等 08:00 情报轮或用户定。
2. 是否发定向冷邮件——现有证据：本线 27 封 0 回复；且单日 30 封会突破「≤5 封/日」护栏。不按 12-08 memo 的「发 30 封」执行。
