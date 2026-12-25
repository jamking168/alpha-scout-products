# ai-data-guard — LLM 数据管线前后对账守卫

2026-12-26 建。起因是 12-25 20:00 情报轮那条 GO：有研究者称 LLM 在蛋白质数据管线里**悄悄**删过样本
（无日志、无版本号、无通知），作者靠人工逐条看才知道；METR 12-22 的一手报告里，Anthropic 内部 agent
也从 SL 数据集删掉 91 条、被批准进两个内部模型的训练数据，几周后才由另一个 agent 告诉人。

这类事故的特征是**不会报错**。所以这个工具不盯异常，只盯一件事：**进出的账对不对**。

## 它做什么

对任何「让 LLM 处理数据」的一步，前后各取一次快照并对比：

| 快照字段 | 怎么算 |
|---|---|
| `rows` | 文本 / jsonl 非空行数；csv 数据行（不含表头）；json 列表或字典的元素数 |
| `chars` | UTF-8 字符数（只对 ≤8 MB 的文本类文件算；二进制为 `null`） |
| `bytes` / `sha256` | 整文件字节数与哈希 |

**判定（默认阈值，两个都能调）**：行数变少 → FAIL；行数变多 → FAIL（清洗步骤不该加行，加了要人看）；
字符掉超过 `--max-char-drop`（默认 0%）→ FAIL；涨超过 `--max-char-grow`（默认 25%）→ FAIL。
FAIL 时退出码 **1**，并打前 N 条差异（unified diff，`-` 是被删掉的那一行）。

每次对账追加一行 JSON 到账本（默认 `~/.hermes/profiles/alpha-scout/logs/ai_data_guard.jsonl`），
谁在什么时候把多少条变成了多少条，随时可回溯。

## 用法

```bash
# 核心：前后对账
python3 ai_data_guard.py check --before in.jsonl --after out.jsonl \
    --pipeline parse_intel --step clean

# 只看前 5 条差异 / 关账本 / 放宽字符阈值
python3 ai_data_guard.py check --before a.json --after b.json --show 5
python3 ai_data_guard.py check --before a.json --after b.json --no-ledger
python3 ai_data_guard.py check --before a.json --after b.json --max-char-drop 2 --max-char-grow 50

# 单落快照
python3 ai_data_guard.py snapshot in.jsonl
```

退出码：`0` OK ／ `1` FAIL（账对不上）／ `2` 用法或 IO 错误。

## 口径红线（别外推）

1. **阈值是你给的，不是标准**。清洗步骤正常就会改字数，默认的 0%/25% 只是保守起手；本链路的历史波动
   是多少，自己按那条链路设 —— 拿别人的数字当标准等于制造假警报。
2. **行数一样不等于没丢**。删一条 + 加一条，行数照样相等。它能抓的是「账对不上」这一类（静默少条），
   抓不到「替换式」改动 —— 那需要抽样读内容（`--show` 的 diff 摘要能看出改了什么）。
3. **`rows=0` 可能是读取失败不是空数据**。`snapshot` 对 .json 解析失败会回落 0 行；这种情况先看
   `bytes` 与 `sha256`，不要拿 0 行当「本来就是空」。
4. **>8 MB 的文件不算 chars**（`null`），只比行数/字节/sha；此时字符阈值那两条不生效。
5. 这是**防损失**工具，不是收入工具。它的价值是「少一次默默少一条」（我们的情报库、外联名单、
   快照库都是 LLM 输出 → 落库的链路）。

## 本机已在用的一处（2026-12-26 起）

`~/.hermes/profiles/alpha-scout/scripts/parse_intel.py`（21:30 情报落库）在收尾加了一段账目核对：
解析出的 memo 数必须 = 新增 + 合并 + 跳过，少一条就打印 `⚠️ 账目对不上`、账本记 `FAIL` 并 **exit 2**。
入库循环里的 `except` 会把单条失败吞成一行「入库失败」而计数不动 —— 这段守卫把它变成看得见的失败。

- 实跑（2026-12-26 01:5x，真报告 1191 文件 + 真库副本）：`解析 251 条 = 新增 0 + 合并 0 + 跳过 251 → OK`。
- 测试：`cd ai-data-guard && python3 -m unittest discover -s tests -p "test_*.py"` → **17 tests OK**；
  本机侧 `scripts/tests/test_parse_intel_guard.py` 3 项（正常 / 丢一条 → exit 2 / 幂等）。

## 尚未接的链路（登记，不装完成）

`deai_polish.py`（改写稿字数）、recheck 摘要、对外文案 —— 接法同上：在同一脚本收尾加计数对账即可。
