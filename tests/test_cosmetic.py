from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tools"))

from build_filters import add_specific, apply_unhide  # noqa: E402


class CosmeticTest(unittest.TestCase):
    def test_a_negated_domain_does_not_swallow_the_ones_after_it(self) -> None:
        specific: dict[str, set[str]] = {}
        add_specific(specific, "a.com,~x.b.com,c.com", ".ad")
        self.assertEqual({"a.com": {".ad"}, "c.com": {".ad"}}, specific)

    def test_a_domain_with_an_excluded_subdomain_is_left_out(self) -> None:
        # 端上按整域后缀套用,hupu.com 的规则会落到 my.hupu.com 上。
        specific: dict[str, set[str]] = {}
        add_specific(specific, "hupu.com,~my.hupu.com,pchome.net", ".ad")
        self.assertEqual({"pchome.net": {".ad"}}, specific)

    def test_unhide_drops_the_generic_selector_and_the_parent_site_rule(self) -> None:
        generic = {".gg", ".keep"}
        specific = {"huanqiu.com": {".ad_all", ".other"}, "huya.com": {"#banner"}}
        counts = apply_unhide(generic, specific, {
            ("sports.qq.com", ".gg"), ("world.huanqiu.com", ".ad_all"), ("huya.com", "#banner"),
            ("nowhere.com", ".unknown"),
        })
        self.assertEqual((1, 2), counts)
        self.assertEqual({".keep"}, generic)
        self.assertEqual({"huanqiu.com": {".other"}}, specific)


if __name__ == "__main__":
    unittest.main()
