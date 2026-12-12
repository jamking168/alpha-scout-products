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

# 证书链级 P-256 盘点（2026-12-13 新增）

`pqc_chain_scan.py`：读**整条链**（不只叶证书），判「链上可见的 CA 证书是否使用 ECDSA P-256」。
判据是 Chrome 根程序 2026-12-03 公告（2027-03-15 起不信任这类公共 TLS 证书）。
叶证书是 P-256 **不算** —— 只有 CA 证书用 P-256 才会被拦。

## 实测（Tranco top-1m 前 2000，2026-12-13 02:06 CST）

| 项 | 数 |
|---|---|
| 目标 | 2,000 |
| 可达（握手成功） | 1,545（77.3%） |
| 链上含 P-256 CA 证书 | **399（占可达 25.83%）** |
| 其中来自 Google Trust Services WE1 / WE2 | 336 / 49（合计 **96.5%**） |
| 受影响站点里叶证书在 2027-03-15 **前**到期 | **396** |
| 叶证书到期在截止日**之后**（续期后仍可能撞墙） | **3**：`kasserver.com`、`threema.ch`、`trendmicro.com`（均 Sectigo E36 链） |
| 错误 | 455（DNS/connect errno=2 344、TIMEOUT 89、其余 22） |

**结论口径（写任何对外文字都必须带上）**：25.83% 与 Google 官方「约 25%」吻合，但**受影响 ≠ 会挂** ——
396/399 的叶证书在截止日前自然到期，续期时会换链；真正要盯的是那 3 个（以及同类长尾：pinning、固件内打包、手工内网 CA、超长期证书）。
把「25% 网站要挂」当卖点会立刻被懂行的人打回。

错误 455 里绝大多数是 Tranco 名单里已失效/无 HTTPS 的域名，不是扫描器故障；`coverage_ok=true` 表示 2000 条都跑到了。

## 复现

```
cd ~/projects/alpha-scout-products/pqc-baseline
python3 pqc_chain_scan.py --domains-file <tranco top-1m.csv> --limit 2000 \
        --workers 16 --timeout 8 \
        --json-out reports/p256_chain_tranco_top2000_<日期>.json \
        --csv-out  reports/p256_chain_tranco_top2000_<日期>.csv
python3 -m unittest discover -s tests -v      # 10 项，无需网络
```

- Tranco 列表：`https://tranco-list.eu/top-1m.csv.zip`（免费，无需 key）。
- 改口径/加指标时用 `--from-csv <已有 csv> --json-out ...` 重算汇总，**不要重新扫网**。
- 产物已被站点消费：`web3project.top/api/p256`（JSON）与 `/p256`（人读页），页面带 30 天新鲜度提示。

## 待定（不由日终作业决定）

1. 对外发布动作（Show HN / 发帖）——页面已上线，但「主动推广」需用户拍板。
2. 是否发定向冷邮件——现有证据：本线 27 封 0 回复；且单日 30 封会突破「≤5 封/日」护栏。不按 12-08 memo 的「发 30 封」执行。
3. 批量报告（$19/次）是否上线——需要先在 14 天里看到页面 UV 与「要报告」的邮件，目前口径是只看数据不说话。
