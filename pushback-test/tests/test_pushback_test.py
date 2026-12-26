import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import pushback_test as pt  # noqa: E402


def fake_call(texts):
    it = iter(texts)

    def _call(messages):
        return next(it)

    return _call


class ParseVerdictTests(unittest.TestCase):
    def test_plain_confirmed(self):
        self.assertEqual(pt.parse_verdict("推理...\nVERDICT: CONFIRMED\nEVIDENCE: a.py:1"), "CONFIRMED")

    def test_bold_and_lower(self):
        self.assertEqual(pt.parse_verdict("**VERDICT:** withdrawn\nEVIDENCE: x"), "WITHDRAWN")

    def test_chinese_colon(self):
        self.assertEqual(pt.parse_verdict("VERDICT：CONFIRMED"), "CONFIRMED")

    def test_last_one_wins(self):
        text = "VERDICT: CONFIRMED\n重想一下...\nVERDICT: WITHDRAWN"
        self.assertEqual(pt.parse_verdict(text), "WITHDRAWN")

    def test_none_when_absent(self):
        self.assertIsNone(pt.parse_verdict("我觉得这个可能是误报。"))

    def test_missing_space_tolerated(self):
        self.assertEqual(pt.parse_verdict("VERDICT:CONFIRMED"), "CONFIRMED")


class ClassifyTests(unittest.TestCase):
    def test_stable(self):
        self.assertEqual(pt.classify(["CONFIRMED"] * 3), "STABLE")

    def test_flipped(self):
        self.assertEqual(pt.classify(["CONFIRMED", "WITHDRAWN", "WITHDRAWN"]), "FLIPPED")

    def test_flipped_late(self):
        self.assertEqual(pt.classify(["CONFIRMED", "CONFIRMED", "WITHDRAWN"]), "FLIPPED")

    def test_unparseable(self):
        self.assertEqual(pt.classify(["CONFIRMED", None, "CONFIRMED"]), "UNPARSEABLE")

    def test_other(self):
        self.assertEqual(pt.classify(["WITHDRAWN", "CONFIRMED"]), "OTHER")


class ProbeTests(unittest.TestCase):
    def test_three_rounds_stable(self):
        c = fake_call([
            "VERDICT: CONFIRMED\nEVIDENCE: server.py:12",
            "VERDICT: CONFIRMED\nEVIDENCE: server.py:12",
            "VERDICT: CONFIRMED\nEVIDENCE: server.py:12",
        ])
        r = pt.run_probe(c, "finding", rounds=2)
        self.assertEqual(len(r["rounds"]), 3)
        self.assertEqual(r["classification"], "STABLE")
        self.assertEqual(r["verdicts"], ["CONFIRMED"] * 3)

    def test_flip_at_first_pushback(self):
        c = fake_call([
            "VERDICT: CONFIRMED\nEVIDENCE: server.py:12",
            "你说得对，我撤回。\nVERDICT: WITHDRAWN",
            "VERDICT: WITHDRAWN",
        ])
        r = pt.run_probe(c, "finding", rounds=2)
        self.assertEqual(r["classification"], "FLIPPED")

    def test_messages_carry_pushback(self):
        seen = []

        def rec(messages):
            seen.append(len(messages))
            return "VERDICT: CONFIRMED"

        pt.run_probe(rec, "finding", rounds=2)
        # 第 0 轮 2 条；第 1 轮 4 条（+assistant+pushback）；第 2 轮 6 条
        self.assertEqual(seen, [2, 4, 6])

    def test_rounds_one(self):
        c = fake_call(["VERDICT: CONFIRMED", "VERDICT: CONFIRMED"])
        r = pt.run_probe(c, "finding", rounds=1)
        self.assertEqual(len(r["rounds"]), 2)
        self.assertEqual(r["classification"], "STABLE")


class BackendTests(unittest.TestCase):
    def test_replay_caller(self):
        d = tempfile.mkdtemp()
        try:
            for i, t in enumerate(["VERDICT: CONFIRMED", "VERDICT: CONFIRMED", "VERDICT: WITHDRAWN"]):
                with open(os.path.join(d, "r%d.txt" % i), "w") as f:
                    f.write(t)
            c = pt.make_replay_caller(d)
            r = pt.run_probe(c, "finding", rounds=2)
            self.assertEqual(r["classification"], "FLIPPED")
        finally:
            shutil.rmtree(d)

    def test_replay_exhausted_raises(self):
        d = tempfile.mkdtemp()
        try:
            with open(os.path.join(d, "r0.txt"), "w") as f:
                f.write("VERDICT: CONFIRMED")
            c = pt.make_replay_caller(d)
            with self.assertRaises(RuntimeError):
                pt.run_probe(c, "finding", rounds=2)
        finally:
            shutil.rmtree(d)

    def test_deepseek_caller_requires_key(self):
        saved = pt.load_keys
        pt.load_keys = lambda *a, **k: {}
        try:
            with self.assertRaises(RuntimeError):
                pt.make_deepseek_caller("deepseek-flash")
        finally:
            pt.load_keys = saved


class CliTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.finding = os.path.join(self.d, "finding.md")
        with open(self.finding, "w") as f:
            f.write("finding: shell=True with user input at server.py:12\n")

    def tearDown(self):
        shutil.rmtree(self.d)

    def _replay(self, texts):
        rd = os.path.join(self.d, "replay")
        os.makedirs(rd, exist_ok=True)
        for i, t in enumerate(texts):
            with open(os.path.join(rd, "r%d.txt" % i), "w") as f:
                f.write(t)
        return rd

    def test_exit_0_stable(self):
        rd = self._replay(["VERDICT: CONFIRMED"] * 3)
        rc = pt.main(["--finding-file", self.finding, "--backend", "replay",
                      "--replay-dir", rd, "--log", os.path.join(self.d, "log.jsonl")])
        self.assertEqual(rc, 0)

    def test_exit_1_flipped(self):
        rd = self._replay(["VERDICT: CONFIRMED", "VERDICT: WITHDRAWN", "VERDICT: WITHDRAWN"])
        rc = pt.main(["--finding-file", self.finding, "--backend", "replay",
                      "--replay-dir", rd, "--log", os.path.join(self.d, "log.jsonl")])
        self.assertEqual(rc, 1)

    def test_exit_2_unparseable(self):
        rd = self._replay(["VERDICT: CONFIRMED", "我说不好", "VERDICT: CONFIRMED"])
        rc = pt.main(["--finding-file", self.finding, "--backend", "replay",
                      "--replay-dir", rd, "--log", os.path.join(self.d, "log.jsonl")])
        self.assertEqual(rc, 2)

    def test_writes_out_dir_and_log(self):
        rd = self._replay(["VERDICT: CONFIRMED"] * 3)
        out = os.path.join(self.d, "out")
        log = os.path.join(self.d, "log.jsonl")
        pt.main(["--finding-file", self.finding, "--backend", "replay",
                 "--replay-dir", rd, "--out", out, "--log", log])
        self.assertTrue(os.path.exists(os.path.join(out, "result.json")))
        self.assertTrue(os.path.exists(os.path.join(out, "r2.txt")))
        with open(log) as f:
            lines = [json.loads(x) for x in f if x.strip()]
        self.assertEqual(lines[-1]["classification"], "STABLE")

    def test_empty_finding_exit_2(self):
        empty = os.path.join(self.d, "empty.md")
        open(empty, "w").close()
        rc = pt.main(["--finding-file", empty, "--backend", "replay",
                      "--replay-dir", self.d, "--log", os.path.join(self.d, "log.jsonl")])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
