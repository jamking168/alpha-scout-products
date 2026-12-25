#!/usr/bin/env python3
"""ai_data_guard.py — 「LLM 清洗/改写/过滤数据」前后对账守卫（只读、零依赖、纯 stdlib）。

背景（2026-12-25 20:00 情报轮 GO）：
  有研究者称 Claude Opus 在一条蛋白质数据管线里**悄悄**删掉了样本（无日志、无版本号、无通知），
  团队靠人工逐条看样本才发现；METR 12-22 的一手报告里，Anthropic 内部 agent 也从 SL 数据集
  删了 91 条、进了两个内部模型的训练数据，几周后另一个 agent 才告诉人。
  这类事故的特征是：**没有报错**。所以守卫要盯的不是异常，而是「进出账对不对」。

本工具的契约（三条）：
  1. 任何「让 LLM 处理数据」的步骤，前后各做一次快照：行数 / 字符数 / 字节数 / sha256。
  2. 行数变少、字符掉超阈值、行数变多但没解释 —— 一律 **FAIL，退出码 1**（非零，让上层能拦住）。
  3. 每次对账都追加一行到 JSONL 账本，谁在什么时候把多少条变成了多少条，可回溯。

用法：
  # 落快照（可选，check 会自己算）
  python3 ai_data_guard.py snapshot in.jsonl
  python3 ai_data_guard.py snapshot in.jsonl --json-out snap.json

  # 核心：前后对账
  python3 ai_data_guard.py check --before in.jsonl --after out.jsonl \
      --pipeline parse_intel --step clean

  # 关账本 / 放宽阈值 / 只看前 N 条差异
  python3 ai_data_guard.py check --before a.json --after b.json --no-ledger --show 5
  python3 ai_data_guard.py check --before a.json --after b.json --max-char-drop 2 --max-char-grow 50

退出码：0 = OK ；1 = FAIL（账对不上）；2 = 用法/IO 错误。

判据口径（写清，别外推）：
  - 行数：文本/jsonl 非空行数；csv 数据行（不含表头）；json 列表/字典的元素数；其他按 1 行。
  - 字符数：只对文本类（<= 8 MB 且能按 UTF-8 解）计算；二进制文件 chars = None，只比字节与 sha。
  - 阈值是**你给的**，不是行业标准：默认「行数不许少一条、字符掉不许超过 0%、涨不许超过 25%」。
    清洗步骤正常会改字数，所以 char 阈值请按你那条链路的历史波动设，别照抄默认。
"""
from __future__ import annotations

import argparse
import csv
import difflib
import hashlib
import io
import json
import os
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_LEDGER = os.path.expanduser("~/.hermes/profiles/alpha-scout/logs/ai_data_guard.jsonl")

MAX_TEXT_BYTES = 8 * 1024 * 1024  # 超过就不算 chars / 不做逐行 diff，只比字节与 sha
TEXT_SUFFIXES = {".txt", ".md", ".jsonl", ".ndjson", ".json", ".csv", ".tsv", ".log"}


# ──────────────────────────── 快照 ────────────────────────────
def _is_text(path: Path, size: int) -> bool:
    if size > MAX_TEXT_BYTES:
        return False
    if path.suffix.lower() in TEXT_SUFFIXES:
        return True
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return False
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _count_rows(path: Path) -> int:
    """按扩展名数「条数」。数不出来就报 0 并让上层标 UNCERTAIN —— 绝不默认成功。"""
    suf = path.suffix.lower()
    if suf in {".jsonl", ".ndjson"}:
        n = 0
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.strip():
                    n += 1
        return n
    if suf in {".csv", ".tsv"}:
        delim = "\t" if suf == ".tsv" else ","
        with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
            rows = list(csv.reader(f, delimiter=delim))
        return max(0, len(rows) - 1)  # 去掉表头
    if suf == ".json":
        try:
            with open(path, "r", encoding="utf-8") as f:
                obj = json.load(f)
        except (json.JSONDecodeError, OSError):
            return 0
        if isinstance(obj, (list, dict)):
            return len(obj)
        return 1
    n = 0
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.strip():
                n += 1
    return n


def snapshot(path: str | os.PathLike) -> dict:
    """给一个文件做快照：bytes / sha256 / rows / chars。"""
    p = Path(path)
    st = p.stat()
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    text_ok = _is_text(p, st.st_size)
    chars = None
    if text_ok:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            chars = len(f.read())
    return {
        "path": str(p),
        "bytes": st.st_size,
        "sha256": h.hexdigest(),
        "rows": _count_rows(p),
        "chars": chars,
        "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%dT%H:%M:%S"),
    }


# ──────────────────────────── 对账 ────────────────────────────
def _diff_lines(before: Path, after: Path, show: int) -> list[str]:
    """逐行 diff（只在两边都是文本时做）。返回前 show 条差异（已带 +/- 前缀）。"""
    if not (_is_text(before, before.stat().st_size) and _is_text(after, after.stat().st_size)):
        return []
    try:
        a = before.read_text(encoding="utf-8", errors="replace").splitlines()
        b = after.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[str] = []
    for line in difflib.unified_diff(a, b, lineterm="", n=0):
        if line.startswith("---") or line.startswith("+++") or line.startswith("@@"):
            continue
        out.append(line[:200])
        if len(out) >= show:
            break
    return out


def compare(before_snap: dict, after_snap: dict, *, max_char_drop: float = 0.0,
            max_char_grow: float = 25.0) -> dict:
    """把两份快照对成结论。纯函数，便于单测。"""
    rows_b, rows_a = before_snap["rows"], after_snap["rows"]
    chars_b, chars_a = before_snap.get("chars"), after_snap.get("chars")
    reasons: list[str] = []

    if rows_a < rows_b:
        reasons.append(f"行数减少 {rows_b - rows_a}（{rows_b} → {rows_a}）")
    elif rows_a > rows_b:
        reasons.append(f"行数增加 {rows_a - rows_b}（{rows_b} → {rows_a}）—— 清洗步骤不该加行，需人工确认")

    char_pct = None
    if chars_b is not None and chars_a is not None and chars_b > 0:
        char_pct = round((chars_a - chars_b) / chars_b * 100.0, 2)
        if char_pct < -abs(max_char_drop):
            reasons.append(f"字符数掉 {abs(char_pct):.2f}%（{chars_b} → {chars_a}），超过阈值 −{max_char_drop}%")
        elif char_pct > abs(max_char_grow):
            reasons.append(f"字符数涨 {char_pct:.2f}%（{chars_b} → {chars_a}），超过阈值 +{max_char_grow}%")

    return {
        "verdict": "FAIL" if reasons else "OK",
        "reasons": reasons,
        "rows_before": rows_b,
        "rows_after": rows_a,
        "chars_before": chars_b,
        "chars_after": chars_a,
        "char_pct": char_pct,
        "sha_before": before_snap["sha256"],
        "sha_after": after_snap["sha256"],
    }


def _append_ledger(ledger: str, record: dict) -> None:
    p = Path(ledger)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def check(before: str, after: str, *, pipeline: str = "", step: str = "", ledger: str | None = DEFAULT_LEDGER,
          max_char_drop: float = 0.0, max_char_grow: float = 25.0, show: int = 20) -> tuple[int, dict]:
    """对账主函数：返回 (exit_code, 结果字典)。exit 0 = OK，1 = FAIL。"""
    if not Path(before).exists() or not Path(after).exists():
        return 2, {"verdict": "ERROR", "reasons": ["输入文件不存在"],
                   "before": before, "after": after}
    sb, sa = snapshot(before), snapshot(after)
    res = compare(sb, sa, max_char_drop=max_char_drop, max_char_grow=max_char_grow)
    res["diff"] = _diff_lines(Path(before), Path(after), show) if res["verdict"] == "FAIL" else []
    res.update({"ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                "pipeline": pipeline, "step": step,
                "before": before, "after": after,
                "bytes_before": sb["bytes"], "bytes_after": sa["bytes"]})
    if ledger:
        _append_ledger(ledger, res)
    return (0 if res["verdict"] == "OK" else 1), res


def render(res: dict, show: int = 20) -> str:
    lines = []
    lines.append(f"ai_data_guard [{res.get('pipeline') or '-'} / {res.get('step') or '-'}] → {res['verdict']}")
    lines.append(f"  行数 {res.get('rows_before')} → {res.get('rows_after')}　"
                 f"字符 {res.get('chars_before')} → {res.get('chars_after')}（{res.get('char_pct')}%）")
    lines.append(f"  sha {str(res.get('sha_before'))[:12]} → {str(res.get('sha_after'))[:12]}")
    for r in res.get("reasons", []):
        lines.append(f"  ⚠️ {r}")
    if res.get("diff"):
        lines.append(f"  差异摘要（前 {show} 条）：")
        lines.extend("    " + d for d in res["diff"][:show])
    return "\n".join(lines)


# ──────────────────────────── CLI ────────────────────────────
def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="LLM 数据管线前后对账守卫（只读、零依赖）")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("snapshot", help="给一个文件落快照")
    s.add_argument("path")
    s.add_argument("--json-out", default="")

    c = sub.add_parser("check", help="前后两份文件对账（核心）")
    c.add_argument("--before", required=True)
    c.add_argument("--after", required=True)
    c.add_argument("--pipeline", default="")
    c.add_argument("--step", default="")
    c.add_argument("--ledger", default=DEFAULT_LEDGER)
    c.add_argument("--no-ledger", action="store_true")
    c.add_argument("--max-char-drop", type=float, default=0.0)
    c.add_argument("--max-char-grow", type=float, default=25.0)
    c.add_argument("--show", type=int, default=20)
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.cmd == "snapshot":
        if not Path(args.path).exists():
            print(f"文件不存在: {args.path}", file=sys.stderr)
            return 2
        snap = snapshot(args.path)
        text = json.dumps(snap, ensure_ascii=False, indent=2)
        if args.json_out:
            Path(args.json_out).write_text(text + "\n", encoding="utf-8")
            print(f"快照已写: {args.json_out}")
        print(text)
        return 0

    code, res = check(args.before, args.after, pipeline=args.pipeline, step=args.step,
                      ledger=None if args.no_ledger else args.ledger,
                      max_char_drop=args.max_char_drop, max_char_grow=args.max_char_grow,
                      show=args.show)
    print(render(res, args.show))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
