#!/usr/bin/env python3
"""btc_quantum_exposure 的离线回归测试（不联网）。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from btc_quantum_exposure import script_type, address_type, EXPOSURE  # noqa: E402


class TestScriptType(unittest.TestCase):
    def test_p2pkh(self):
        # OP_DUP OP_HASH160 <20B> OP_EQUALVERIFY OP_CHECKSIG
        self.assertEqual(script_type("76a914" + "11" * 20 + "88ac"), "P2PKH")

    def test_p2wpkh(self):
        self.assertEqual(script_type("0014" + "22" * 20), "P2WPKH")

    def test_p2wsh(self):
        self.assertEqual(script_type("0020" + "33" * 32), "P2WSH")

    def test_p2tr(self):
        self.assertEqual(script_type("5120" + "44" * 32), "P2TR")

    def test_p2pk_compressed(self):
        # 33 字节压缩公钥 P2PK
        self.assertEqual(script_type("21" + "02" + "55" * 32 + "ac"), "P2PK")

    def test_p2pk_uncompressed(self):
        self.assertEqual(script_type("41" + "04" + "66" * 64 + "ac"), "P2PK")

    def test_op_return(self):
        self.assertEqual(script_type("6a0b68656c6c6f20776f726c64"), "OP_RETURN")

    def test_garbage_does_not_crash(self):
        self.assertIn(script_type("zz"), ("UNPARSEABLE", "OTHER"))
        self.assertEqual(script_type(""), "EMPTY")

    def test_exposure_map_covers_all_types(self):
        for t in ("P2PK", "P2TR", "P2PKH", "P2WPKH", "P2SH", "P2WSH",
                  "OP_RETURN", "BARE_MULTISIG", "OTHER", "EMPTY", "UNPARSEABLE"):
            self.assertIn(t, EXPOSURE)
        # 关键判定：裸公钥输出必须是 HIGH，不能被降级
        self.assertEqual(EXPOSURE["P2PK"][0], "HIGH")
        self.assertEqual(EXPOSURE["P2TR"][0], "HIGH")
        self.assertEqual(EXPOSURE["P2PKH"][0], "CONDITIONAL")


class TestAddressType(unittest.TestCase):
    def test_satoshi_address(self):
        self.assertEqual(address_type("1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa")[0], "P2PKH")

    def test_p2sh(self):
        self.assertEqual(address_type("3J98t1WpEZ73CNmQviecrnyiWrnqRhWNLy")[0], "P2SH")

    def test_p2tr_prefix(self):
        a = "bc1p9py4d9kcp8sz58p7ww4rtfqdhlgtg9sw2fp45wawfy2lvearxflqsn7q6p"
        self.assertEqual(address_type(a)[0], "P2TR")

    def test_bad_checksum_not_guessed(self):
        self.assertEqual(address_type("1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa")[0], "P2PKH")
        self.assertEqual(address_type("1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNX")[0], "UNKNOWN")


if __name__ == "__main__":
    unittest.main(verbosity=2)
