# 发布链体检（supplychain-check）

只读检查一个公开 GitHub 仓库把「发布权」交给了谁。来自情报 #27690 / #27467 / #27471
（HashiCorp HCSEC-2026-64 之后的现成买家）。**不写、不改、不提交任何东西**，只读公开 API。

## 为什么做这个

HashiCorp 官方公告（HCSEC-2026-64，2026-12-07 首发）确认 CI 系统出现恶意活动，12-09 升级为
**HCP Terraform 环境未授权访问**，12-11 更新写明「a small subset of customers have been impacted」
且**服务仍在暂停**（status.hashicorp.com 2026-12-13 复核仍为 suspended，HCP Waypoint 同受影响）。

memo #27471 已经更正过一次口径，这里再钉一次：12-08 更新原文是 Signore1 **签名密钥未被窃取**
（"did not identify evidence that the key was compromised or exfiltrated"）、已发布版本完整性通过。
所以对外只能讲「把官方建议落成可审计的证据」，不能讲「密钥被盗」。这条写在这里，防止下一轮又写反。

## 五项规则（判据写死在代码里）

| 检查 | fail 判据 | 为什么这个判据 |
|---|---|---|
| `action_pin` | 任一 `uses:` 的 ref 不是 40 位 commit SHA（tag/branch 都算） | tag 可被移动，pin SHA 是唯一能锁住第三方 action 的方式 |
| `secret_hygiene` | 私钥文件（`id_rsa`/`*.key`/`*.p12`）入库；workflow 里写死凭据；**读到内容且确有凭据**的 `.env` | 证书（`.pem`）是公开的，不算；读不到内容不判 fail |
| `oidc_scope` | 同一个 workflow 里同时出现 `pull_request_target`/PR head 检出 **与** `id-token: write`（或 `permissions: write-all`） | 只有「PR 可控代码 + 云凭据签发」同文件才是提权链，分开出现是正常用法 |
| `artifact_signed` | 有发布动作（gh-release / npm publish / docker push / goreleaser）却找不到 cosign / sigstore / SLSA / attest | 发布物没有可验证来源 |
| `terraform_lock` | 根模块有 `.tf` 但无 `terraform.lock.hcl`、lock 无 `h1:` 哈希、或 CI 跑 `terraform init -upgrade` | 子目录是可复用 module，按惯例不提交 lock，不判 |

评级：任一关键项（pin / 凭据 / OIDC）fail，或 ≥2 项 fail → RED；1 项 fail → YELLOW；否则 GREEN。

## 实测（2026-12-13，21 个仓库 = 自己 10 + 公开 11）

```
python3 supplychain_check.py --repos-file repos_sample.txt \
  --json reports/supplychain_20261213.json --csv reports/supplychain_20261213.csv
```

| 检查 | 可判仓库 | fail | 命中率 |
|---|---|---|---|
| `action_pin` | 13 | 5 | **38.5%** |
| `secret_hygiene` | 13 | 0 | 0% |
| `oidc_scope` | 13 | 4 | **30.8%** |
| `artifact_signed` | 3 | 1 | 33.3% |
| `terraform_lock` | 0 | — | 不可判 |

整体：GREEN 12 / RED 8 / SKIP 1（空仓库）。自己的 10 个仓库：8 GREEN、1 RED（fork 来的
awesome 列表用了 `@v7`/`@v4` tag）、1 SKIP。

### 结论（按 memo 的「命中率 <20% 就别外发」判据）

- **可外发**：`action_pin`（38.5%）、`oidc_scope`（30.8%）——这两类在成熟项目里都真实存在，
  连 `actions/checkout` 自己的仓库都有 tag 引用，`rust-lang/rust`、`grafana/grafana`、
  `hashicorp/vault` 存在 PR 目标 + OIDC 同文件组合。
- **不外发**：`secret_hygiene` 命中 0/13。不是规则错了，是**这个市场已经被 GitHub secret
  scanning 吃掉**——"明文凭据入库"作为卖点没有需求。保留为内部检查项。
- **不可判、不许卖**：`terraform_lock` 在开源样本上 0 个可判（根模块用 Terraform 的极少）。
  它是「客户仓库」场景规则，不能拿开源样本的 0 当「大家都合规」，也不能当卖点统计。

## 假阳性校准记录（这些坑都改成了单测）

1. `kubernetes/kubernetes`：37 个 `testdata/*.pem` 被判「凭据入库」→ 测试证书是公开的，
   改为只认私钥文件名 + 内容确认。
2. `prometheus/prometheus`：`uses: $/.github/workflows/fuzz.yml`（仓库内复用）被当成浮动引用
   → `./` 与 `$/` 前缀跳过。
3. `hashicorp/terraform`：`internal/.../testdata/.terraform.lock.hcl` 无 h1 被判 lock 有问题
   → 夹具目录一律排除。
4. `docker/compose`：`docker/docs/.github/workflows/x.yml@main` 是 vendored 目录里的引用，
   仍按浮动引用计入（这是真命中，不修）。
5. OIDC：最初按「仓库里同时存在 PR 目标文件与 id-token 文件」判 fail，13 个样本里误报 6 个
   → 改为**同文件**组合后降到 4 个（剩下 4 个逐个看过，都是真的）。

## 制品校验（HashiCorp 官方 SHA256SUMS）

```
python3 supplychain_check.py --artifact-mode hashicorp --product terraform --version 1.9.8
# PASS: terraform_1.9.8_linux_amd64.zip sha256=186e0145f5e5f2eb97cbd785bc78f21bae4ef15119349f6ad4fa535b83b10df8 \
#       expected=186e0145... bytes=27041434
# 版本不存在时 HTTP 404 → 非 0 退出（不会把"查不到"说成"通过"）
```

只做 SHA256SUMS 对照，**没有**做 GPG 签名验证（需要 HashiCorp 公钥链，本轮未取）。
所以文案只能写「与官方校验和一致」，不能写「已验签」。

## 公开端点

`/api/supplychain` 只出**聚合比例**，不出仓库名单。理由：单仓库判定可能是假阳性，
公开点名会把「规则没调准」变成「公开指控别人不安全」。

- 代码：`~/projects/revenue/supplychain_view.py`，路由与目录/llms/sitemap 已接。
- 状态（2026-12-13 03:00）：alt 端口实测 200 + 真实 JSON；**生产 8899 仍是 12-07 启动的旧进程**，
  需一次 `systemctl --user restart backtest-landing` 才对外可见（cron 无权重启）。

## 复现

```
cd ~/projects/alpha-scout-products/supplychain-check
python3 tests/test_supplychain_check.py        # 28 项离线单测
python3 supplychain_check.py --repos-file repos_sample.txt --json reports/x.json
python3 inspect_row.py reports/x.json owner/repo   # 看某仓库逐项明细
```
