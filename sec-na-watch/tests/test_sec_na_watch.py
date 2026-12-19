#!/usr/bin/env python3
"""sec_na_watch 的离线测试（不联网）：只验证解析规则与关键词过滤。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sec_na_watch as w  # noqa: E402

SNIPPET = """
<ul>
<li data-list-item-id="a"><a href="/rules-regulations/no-action-interpretive-exemptive-letters/division-corporation-finance-no-action/equiniti-tokenization-program-121826" data-entity-type="node" title="equiniti-tokenization-program-121826">Equiniti Tokenization Program</a>, December 18, 2026</li>
<li data-list-item-id="b"><a href="/investment/some-bank-121526">Some Bank, N.A.</a>, December 15, 2026</li>
<li data-list-item-id="c"><a href="/investment/wt-tok-etf-response-121526">WisdomTree Digital Management, Inc. &#8211; Tokenized Exchange-Traded Funds</a>, December 15, 2026</li>
</ul>
"""


class TestParse(unittest.TestCase):
    def test_items_with_date_and_slug(self):
        items = w.parse_items(SNIPPET, "corpfin")
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["id"], "equiniti-tokenization-program-121826")
        self.assertEqual(items[0]["date"], "December 18, 2026")
        self.assertTrue(items[0]["url"].startswith("https://www.sec.gov/"))
        self.assertEqual(items[2]["date"], "December 15, 2026")

    def test_dedupe_by_slug(self):
        items = w.parse_items(SNIPPET + SNIPPET, "im")
        self.assertEqual(len(items), 3)

    def test_keyword_filter_keeps_tokenization_drops_plain_bank(self):
        items = w.parse_items(SNIPPET, "im")
        hit = [x["title"] for x in items if w.KEYWORDS.search(x["title"])]
        self.assertEqual(len(hit), 2)
        self.assertTrue(any("Equiniti" in t for t in hit))
        self.assertTrue(any("WisdomTree" in t for t in hit))
        self.assertFalse(any("Some Bank" in t for t in hit))

    def test_garbage_html_is_empty_not_crash(self):
        self.assertEqual(w.parse_items("<html>no list</html>", "x"), [])


if __name__ == "__main__":
    unittest.main()
