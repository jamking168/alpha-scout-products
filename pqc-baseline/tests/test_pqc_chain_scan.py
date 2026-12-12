#!/usr/bin/env python3
"""pqc_chain_scan 的判定逻辑测试（unittest，无需网络）。

跑法：
  cd pqc-baseline && python3 -m unittest discover -s tests -v

覆盖的回归点（每条都对应一次真实踩坑或一个会把结论判反的边界）：
  1. 判定只认 **CA 证书**的 P-256 —— 叶证书是 P-256 不算受影响（Chrome 公告口径）。
  2. pkcs7 -text 的字段是「Subject:」不是「subject=」；解析失败必须返回空，绝不默认 SAFE。
  3. 真实链的两个方向都要绿：github.com（GTS/Sectigo P-256 中间证书 → AFFECTED）、
     www.baidu.com（RSA 链 → SAFE）。fixture 是 openssl 实跑输出，不是手抄。
  4. 覆盖率断言：scanned != requested 时 coverage_ok=False；错误按类型计数。
"""
import os
import sys
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
FIX = os.path.join(BASE, "tests", "fixtures")

import pqc_chain_scan as scan  # noqa: E402


def _fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


class ParseAndClassify(unittest.TestCase):
    def test_real_affected_chain(self):
        certs = scan.parse_chain_text(_fixture("chain_github.com.txt"))
        self.assertGreaterEqual(len(certs), 2)
        verdict, bad = scan.classify(certs)
        self.assertEqual(verdict, "AFFECTED")
        self.assertEqual(len(bad), 1)
        self.assertTrue(bad[0]["is_ca"])

    def test_real_safe_chain(self):
        certs = scan.parse_chain_text(_fixture("chain_www.baidu.com.txt"))
        self.assertGreaterEqual(len(certs), 2)
        self.assertEqual(scan.classify(certs)[0], "SAFE")

    def test_leaf_p256_alone_is_not_affected(self):
        # Chrome 只拦「链上 CA 证书用 P-256」；叶证书 P-256 不在规则内。
        certs = [{"subject": "CN=leaf", "issuer": "CA", "is_ca": False,
                  "key_alg": "id-ecPublicKey", "curve": "prime256v1", "not_after": ""},
                 {"subject": "CA", "issuer": "root", "is_ca": True,
                  "key_alg": "rsaEncryption", "curve": "", "not_after": ""}]
        self.assertEqual(scan.classify(certs)[0], "SAFE")

    def test_p256_ca_is_affected(self):
        certs = [{"subject": "CA", "issuer": "root", "is_ca": True,
                  "key_alg": "id-ecPublicKey", "curve": "prime256v1", "not_after": ""}]
        self.assertEqual(scan.classify(certs)[0], "AFFECTED")

    def test_empty_text_parses_to_nothing(self):
        # 解析失败不能伪装成「没问题」
        self.assertEqual(scan.parse_chain_text(""), [])
        self.assertEqual(scan.parse_chain_text("garbage, no certs here"), [])


class Aggregation(unittest.TestCase):
    def _rows(self):
        return [
            {"domain": "a", "status": "AFFECTED", "chain_len": 3, "ca_p256_count": 1,
             "offender_subject": "CN=WE1", "offender_issuer": "CN=GTS", "offender_not_after": "Mar 1 00:00:00 2029 GMT",
             "leaf_key": "id-ecPublicKey", "leaf_curve": "prime256v1", "leaf_not_after": "", "error": ""},
            {"domain": "b", "status": "SAFE", "chain_len": 3, "ca_p256_count": 0,
             "offender_subject": "", "offender_issuer": "", "offender_not_after": "",
             "leaf_key": "rsaEncryption", "leaf_curve": "", "leaf_not_after": "", "error": ""},
            {"domain": "c", "status": "ERROR", "chain_len": 0, "ca_p256_count": 0,
             "offender_subject": "", "offender_issuer": "", "offender_not_after": "",
             "leaf_key": "", "leaf_curve": "", "leaf_not_after": "", "error": "TIMEOUT"},
        ]

    def test_counts_and_pct_exclude_errors(self):
        agg = scan.aggregate(self._rows(), requested=3)
        self.assertEqual((agg["reachable"], agg["affected"], agg["safe"], agg["error"]), (2, 1, 1, 1))
        self.assertEqual(agg["affected_pct_of_reachable"], 50.0)
        self.assertEqual(agg["errors"], {"TIMEOUT": 1})
        self.assertEqual(agg["by_offending_ca"], {"CN=WE1": 1})

    def test_coverage_flag_detects_truncation(self):
        agg = scan.aggregate(self._rows(), requested=10)
        self.assertFalse(agg["coverage_ok"])

    def test_no_reachable_hosts_gives_none_pct(self):
        rows = [{"domain": "x", "status": "ERROR", "chain_len": 0, "ca_p256_count": 0,
                 "offender_subject": "", "offender_issuer": "", "offender_not_after": "",
                 "leaf_key": "", "leaf_curve": "", "leaf_not_after": "", "error": "DNS"}]
        self.assertIsNone(scan.aggregate(rows, requested=1)["affected_pct_of_reachable"])

    def test_deadline_split_says_who_self_heals(self):
        # 叶证书在 2027-03-15 前到期 → 续期时有机会换链（Chrome: >99% 属这类）；
        # 在此之后到期 → 才是「续期后仍会撞墙」的那一小撮。
        rows = [dict(self._rows()[0], domain="old", leaf_not_after="Jun 1 00:00:00 2026 GMT"),
                dict(self._rows()[0], domain="new", leaf_not_after="Jan 1 00:00:00 2028 GMT"),
                dict(self._rows()[0], domain="unk", leaf_not_after="garbage")]
        agg = scan.aggregate(rows, requested=3)
        self.assertEqual(agg["affected_leaf_expires_before_deadline"], 1)
        self.assertEqual(agg["affected_leaf_expires_after_deadline"], 1)
        self.assertEqual(agg["affected_leaf_expiry_unknown"], 1)


class DomainLoading(unittest.TestCase):
    def test_reads_tranco_csv_and_plain_list(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
            f.write("# comment\n1,google.com\n2,github.com\n\nwww.baidu.com\n")
            path = f.name
        try:
            hosts = scan.load_domains(path, limit=3)
        finally:
            os.unlink(path)
        self.assertEqual(hosts, ["google.com", "github.com", "www.baidu.com"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
