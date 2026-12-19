# sec-na-watch — SEC 不行动函（no-action）索引监视

**定位**：A 级一手监管信源的「新增了什么」监视器。零成本、只读公开页、不登录。

## 为什么做

- 2026-12-18 SEC 公司融资部不行动函收录 **Equiniti Tokenization Program**（传统股 ↔ 链上股「同一种股票两种格式」，20% 上限，2027 初运行）。
- 2026-12-15 SEC 投资管理部不行动函收录 **WisdomTree Digital Management – Tokenized Exchange-Traded Funds**。
- 两条都比新闻早、带公文日期、可复算；后续同类函是代币化赛道唯一的「合规进度」硬指标。

## 跑法

```bash
python3 sec_na_watch.py            # 抓两个索引页，只打印新增，新增追加进 state jsonl
python3 sec_na_watch.py --all      # 另打印当前所有匹配条目
python3 sec_na_watch.py --dry-run  # 不写 state
```

- state 默认：`/home/jam/.hermes/profiles/alpha-scout/state/sec_na_watch.jsonl`（`--state` 可改）。
- 首次跑会把两个索引页里的历史匹配项（当前 4 条）全部记为已知，之后只报新增。
- 每源打印 `parsed=N matched=M`：若 `parsed` 突然变 0 说明页面改版，要当天修。

## 抓的是哪两页

| 源 | URL |
|---|---|
| corpfin | https://www.sec.gov/rules-regulations/no-action-interpretive-exemptive-letters/division-corporation-finance-no-action |
| im | https://www.sec.gov/investment/investment-management-no-action-letters |

注：`www.sec.gov/divisions/corpfin/cf-noaction.shtml` 已 301 到上表第一行；`/divisions/investment/noaction.shtml` 与 `/rules-regulations/innovation-exemption` 现为 404（别用）。

## 首跑实测（2026-12-20）

```
[corpfin] parsed=1010 matched=2
[im] parsed=1053 matched=2
known=0 matched_now=4 new=4
  NEW  corpfin      December 18, 2026      Equiniti Tokenization Program
  NEW  im           December 15, 2026      WisdomTree Digital Management, Inc. – Tokenized Exchange-Traded Funds
```

第二跑：`known=4 matched_now=4 new=0`（幂等）。

## 不做

- 不抓正文 PDF、不下载附件（要读函件正文另下，别在本脚本里堆）。
- 不推断法律结论；只记录「谁在哪天拿到/in 了哪类函」。
- 不写 cookie、不带登录态；UA 必须带联系邮箱（SEC fair-access）。
