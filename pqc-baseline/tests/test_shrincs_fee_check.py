#!/usr/bin/env python3
"""shrincs_fee_check 的离线单测（不联网）。

fixture = tests/fixtures/shrincs_utxos_20261225.json（mempool.space 只读快照：
地址 12c6DSiU4Rq3P4ZxziKxzrL5LmMBrzjrJX，230 个 UTXO / 135,275,617 sats）。
断言钉在固定快照上，不依赖任何每天会变的产物。
"""
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import shrincs_fee_check as S  # noqa: E402

FIXTURE = HERE / "fixtures" / "shrincs_utxos_20261225.json"


class TestAnalyzeMath(unittest.TestCase):
    def test_snapshot_at_3_satvb_matches_memo(self):
        d = json.loads(FIXTURE.read_text(encoding="utf-8"))
        vals = [u["value"] for u in d["utxos"]]
        a = S.analyze(vals, 3.0, S.VARIANTS["stateless"], 1.0)
        self.assertEqual(a["n_utxos"], 230)
        self.assertEqual(a["total_sats"], 135275617)
        self.assertEqual(a["median_sats"], 4964)          # nearest-rank，与 12-24 memo 一致
        self.assertEqual(a["median_sats_avg_of_two"], 4719)
        self.assertEqual(a["cost_per_utxo_sats"], 4686.0)  # 1562 vB x 3
        self.assertEqual(a["min_value_to_pass_sats"], 468600)
        self.assertEqual(a["fail_count"], 223)             # memo: 223/230 = 97.0%
        self.assertEqual(a["fail_pct"], 97.0)
        self.assertEqual(a["sweep_cost_sats"], 1077780)    # memo: 合并扫 1,077,780
        self.assertAlmostEqual(a["sweep_cost_pct_of_total"], 0.797, places=2)

    def test_snapshot_at_1_satvb_fail_218(self):
        d = json.loads(FIXTURE.read_text(encoding="utf-8"))
        a = S.analyze([u["value"] for u in d["utxos"]], 1.0)
        self.assertEqual(a["cost_per_utxo_sats"], 1562.0)
        self.assertEqual(a["fail_count"], 218)             # memo: 218/230 = 94.8%
        self.assertEqual(a["fail_pct"], 94.8)

    def test_min_value_to_pass_uses_budget_pct(self):
        a = S.analyze([1_000_000], 2.0, 1562, 5.0)         # 5% 预算 -> 线是 62,480 sats
        self.assertEqual(a["cost_per_utxo_sats"], 3124.0)
        self.assertEqual(a["min_value_to_pass_sats"], 62480)
        self.assertEqual(a["fail_count"], 0)

    def test_empty_input_raises(self):
        with self.assertRaises(ValueError):
            S.analyze([], 3.0)

    def test_zero_values_dropped(self):
        a = S.analyze([0, 1000, 2000], 1.0, 1562, 1.0)
        self.assertEqual(a["n_utxos"], 2)
        self.assertEqual(a["fail_count"], 2)


class TestCliOffline(unittest.TestCase):
    def test_cli_with_fixture_and_fee_rate(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = S.main(["--utxo-file", str(FIXTURE), "--fee-rate", "3"])
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("223 / 230（97.0%）", out)
        self.assertIn("1,077,780", out)
        self.assertIn("SHRINCS 仍是研究提案", out)

    def test_cli_requires_address_or_file(self):
        with self.assertRaises(SystemExit):
            S.main([])


class TestVariants(unittest.TestCase):
    def test_variant_table(self):
        self.assertEqual(S.VARIANTS["stateless"], 1562)
        self.assertEqual(S.VARIANTS["stateful_min"], 254)
        self.assertEqual(S.DEFAULT_VARIANT, "stateless")
        self.assertEqual(S.DEFAULT_REF_RATE, 1.94)


if __name__ == "__main__":
    unittest.main()
