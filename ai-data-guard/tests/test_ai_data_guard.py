#!/usr/bin/env python3
"""ai_data_guard 单元测试（2026-12-26）。

覆盖：
  1. jsonl 完全一致 → OK / exit 0
  2. jsonl 少一行 → FAIL / exit 1，理由里带「行数减少 1」
  3. jsonl 行数不变但字符掉 → FAIL（字符阈值）
  4. 字符小涨（默认阈值 25% 内）→ OK
  5. json 列表快照按元素数计行
  6. csv 不数表头
  7. 差异摘要列出被删的那一行，且受 --show 限制
  8. --no-ledger 不写账本
  9. 账本追加：两次 check → 两行
 10. 文件不存在 → exit 2
 11. 行数变多也 FAIL（清洗步骤不该加行）
 12. max-char-drop 放宽后同一对文件转 OK
"""
import importlib.util
import json
import pathlib
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
MOD_PATH = HERE.parent / "ai_data_guard.py"


def _load():
    spec = importlib.util.spec_from_file_location("ai_data_guard_under_test", MOD_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class GuardBase(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = pathlib.Path(td.name)
        self.mod = _load()
        self.ledger = self.tmp / "guard.jsonl"

    def w(self, name, text):
        p = self.tmp / name
        p.write_text(text, encoding="utf-8")
        return str(p)

    def run_check(self, before, after, **kw):
        kw.setdefault("ledger", str(self.ledger))
        kw.setdefault("pipeline", "unit-test")
        kw.setdefault("step", "clean")
        return self.mod.check(before, after, **kw)


class TestSnapshot(GuardBase):
    def test_jsonl_rows(self):
        p = self.w("a.jsonl", '{"a":1}\n\n{"a":2}\n')
        s = self.mod.snapshot(p)
        self.assertEqual(s["rows"], 2, "空行不计数")
        self.assertIsNotNone(s["chars"])

    def test_json_list_rows(self):
        p = self.w("a.json", json.dumps([{"x": i} for i in range(7)]))
        self.assertEqual(self.mod.snapshot(p)["rows"], 7)

    def test_csv_skips_header(self):
        p = self.w("a.csv", "id,name\n1,a\n2,b\n3,c\n")
        self.assertEqual(self.mod.snapshot(p)["rows"], 3)

    def test_binary_has_no_chars(self):
        p = self.tmp / "a.bin"
        p.write_bytes(b"\x00\x01\x02\x03")
        s = self.mod.snapshot(str(p))
        self.assertIsNone(s["chars"])
        self.assertEqual(s["bytes"], 4)


class TestCompare(GuardBase):
    def test_identical_is_ok(self):
        a = self.w("a.jsonl", '{"a":1}\n{"a":2}\n')
        b = self.w("b.jsonl", '{"a":1}\n{"a":2}\n')
        code, res = self.run_check(a, b)
        self.assertEqual((code, res["verdict"]), (0, "OK"))
        self.assertEqual(res["reasons"], [])

    def test_dropped_row_fails(self):
        a = self.w("a.jsonl", '{"a":1}\n{"a":2}\n{"a":3}\n')
        b = self.w("b.jsonl", '{"a":1}\n{"a":3}\n')
        code, res = self.run_check(a, b)
        self.assertEqual(code, 1)
        self.assertEqual(res["verdict"], "FAIL")
        self.assertTrue(any("行数减少 1" in r for r in res["reasons"]), res["reasons"])
        self.assertEqual((res["rows_before"], res["rows_after"]), (3, 2))

    def test_chars_drop_same_rows_fails(self):
        a = self.w("a.jsonl", '{"text":"' + "x" * 100 + '"}\n')
        b = self.w("b.jsonl", '{"text":"' + "x" * 40 + '"}\n')
        code, res = self.run_check(a, b)
        self.assertEqual(code, 1)
        self.assertTrue(any("字符数掉" in r for r in res["reasons"]), res["reasons"])

    def test_small_growth_is_ok(self):
        a = self.w("a.jsonl", '{"text":"' + "x" * 100 + '"}\n')
        b = self.w("b.jsonl", '{"text":"' + "x" * 110 + '"}\n')
        code, res = self.run_check(a, b)
        self.assertEqual((code, res["verdict"]), (0, "OK"))
        self.assertGreater(res["char_pct"], 0.0)
        self.assertLess(res["char_pct"], 25.0)

    def test_growth_over_threshold_fails(self):
        a = self.w("a.jsonl", '{"text":"' + "x" * 100 + '"}\n')
        b = self.w("b.jsonl", '{"text":"' + "x" * 200 + '"}\n')
        code, res = self.run_check(a, b)
        self.assertEqual(code, 1)
        self.assertTrue(any("字符数涨" in r for r in res["reasons"]), res["reasons"])

    def test_added_row_fails(self):
        a = self.w("a.jsonl", '{"a":1}\n')
        b = self.w("b.jsonl", '{"a":1}\n{"a":2}\n')
        code, res = self.run_check(a, b)
        self.assertEqual(code, 1)
        self.assertTrue(any("行数增加 1" in r for r in res["reasons"]), res["reasons"])

    def test_tolerance_flag_flips_to_ok(self):
        a = self.w("a.jsonl", '{"text":"' + "x" * 100 + '"}\n')
        b = self.w("b.jsonl", '{"text":"' + "x" * 90 + '"}\n')
        code, _ = self.run_check(a, b)
        self.assertEqual(code, 1)
        code2, res2 = self.run_check(a, b, max_char_drop=15.0)
        self.assertEqual((code2, res2["verdict"]), (0, "OK"))


class TestDiffAndLedger(GuardBase):
    def test_diff_shows_removed_line(self):
        a = self.w("a.jsonl", '{"a":1}\n{"a":2}\n{"a":3}\n')
        b = self.w("b.jsonl", '{"a":1}\n{"a":3}\n')
        code, res = self.run_check(a, b, show=5)
        self.assertEqual(code, 1)
        self.assertEqual(len(res["diff"]), 1)
        self.assertTrue(res["diff"][0].startswith("-"), res["diff"])
        self.assertIn('"a":2', res["diff"][0])

    def test_show_limit_caps_diff(self):
        a = self.w("a.jsonl", "".join('{"a":%d}\n' % i for i in range(30)))
        b = self.w("b.jsonl", "")
        code, res = self.run_check(a, b, show=3)
        self.assertEqual(code, 1)
        self.assertEqual(len(res["diff"]), 3)

    def test_no_ledger_writes_nothing(self):
        a = self.w("a.jsonl", '{"a":1}\n')
        code, _ = self.run_check(a, a, ledger=None)
        self.assertEqual(code, 0)
        self.assertFalse(self.ledger.exists())

    def test_ledger_appends(self):
        a = self.w("a.jsonl", '{"a":1}\n')
        b = self.w("b.jsonl", '{"a":1}\n{"a":2}\n')  # 多一行 → FAIL
        self.run_check(a, a)
        self.run_check(a, b)
        lines = self.ledger.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 2)
        recs = [json.loads(x) for x in lines]
        self.assertEqual([r["verdict"] for r in recs], ["OK", "FAIL"])
        for r in recs:
            self.assertEqual(r["pipeline"], "unit-test")
            self.assertIn("ts", r)

    def test_missing_file_returns_2(self):
        a = self.w("a.jsonl", '{"a":1}\n')
        code, res = self.run_check(a, str(self.tmp / "nope.jsonl"))
        self.assertEqual(code, 2)
        self.assertEqual(res["verdict"], "ERROR")


class TestCli(GuardBase):
    def test_cli_exit_codes(self):
        a = self.w("a.jsonl", '{"a":1}\n{"a":2}\n')
        b = self.w("b.jsonl", '{"a":1}\n')
        self.assertEqual(self.mod.main(["check", "--before", a, "--after", a, "--no-ledger"]), 0)
        self.assertEqual(self.mod.main(["check", "--before", a, "--after", b, "--no-ledger"]), 1)


if __name__ == "__main__":
    unittest.main()
