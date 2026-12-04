from __future__ import annotations

import pathlib
import tempfile
import unittest

from tools.allowlist import apply_allowlist, load_allowlist, parents


class AllowlistTest(unittest.TestCase):
    def load(self, text: str) -> set[str]:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = pathlib.Path(temp_dir) / "allowlist.txt"
            path.write_text(text, encoding="utf-8")
            return load_allowlist(path)

    def test_comments_and_inline_notes_are_stripped(self) -> None:
        self.assertEqual(
            {"js.stripe.com", "imasdk.googleapis.com"},
            self.load("# 头注释\n\nimasdk.googleapis.com   # 拦了视频不起播\njs.stripe.com\n"),
        )

    def test_a_typo_is_refused_rather_than_silently_ignored(self) -> None:
        # 放行表里拼错一个字 = 这条放行根本不存在,而且悄无声息 —— 宁可整包构建失败。
        with self.assertRaises(ValueError):
            self.load("imasdk googleapis com\n")

    def test_empty_allowlist_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.load("# 只有注释\n")

    def test_parents_stop_before_the_public_suffix(self) -> None:
        self.assertEqual(["googleapis.com"], parents("imasdk.googleapis.com"))
        self.assertEqual(["b.example.com", "example.com"], parents("a.b.example.com"))

    def test_only_the_exact_host_is_released(self) -> None:
        # hcaptcha 的 js./api. 是功能面,a./stats. 是纯埋点 —— 精确匹配才能只放前者。
        pool = {"hcaptcha.com", "js.hcaptcha.com", "a.hcaptcha.com", "stats.hcaptcha.com"}
        kept, removed, shadowed = apply_allowlist(pool, {"hcaptcha.com", "js.hcaptcha.com"})
        self.assertEqual({"a.hcaptcha.com", "stats.hcaptcha.com"}, kept)
        self.assertEqual({"hcaptcha.com", "js.hcaptcha.com"}, removed)
        self.assertEqual(set(), shadowed)

    def test_a_blocked_parent_makes_the_release_a_no_op(self) -> None:
        # 端上是整域后缀匹配:父域还在表里,摘掉子域等于没摘。这种情况必须报出来,不能默默发版。
        _, _, shadowed = apply_allowlist({"googleapis.com"}, {"imasdk.googleapis.com"})
        self.assertEqual({"imasdk.googleapis.com"}, shadowed)

    def test_shipped_allowlist_covers_the_ima_sdk(self) -> None:
        # 这条是本表存在的理由:播放器在 play() 前等 window.google.ima,拦掉就永远不起播。
        self.assertIn("imasdk.googleapis.com", load_allowlist())


if __name__ == "__main__":
    unittest.main()
