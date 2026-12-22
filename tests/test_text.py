from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from smule_auto.text import (
    build_aliases,
    line_fits_smule,
    load_custom_aliases,
    norm_word,
    sim,
    smule_wrap,
    tokenize_line,
)


class TextTests(unittest.TestCase):
    def test_malay_indonesian_aliases(self) -> None:
        for word in ("tidak", "tak", "gak", "nggak", "enggak"):
            self.assertEqual(norm_word(word, "ms"), "tak")
        self.assertEqual(norm_word("yg", "ms"), "yang")
        self.assertEqual(norm_word("dgn", "id"), "dengan")
        self.assertEqual(norm_word("tuk", "ms"), "untuk")
        self.assertEqual(norm_word("gimana", "id"), "bagaimana")
        self.assertEqual(norm_word("karna", "id"), "karena")

    def test_english_aliases_and_folding(self) -> None:
        self.assertEqual(norm_word("gonna", "en"), "going")
        self.assertEqual(norm_word("wanna", "en"), "want")
        self.assertEqual(norm_word("ain't", "en"), "aint")
        self.assertEqual(norm_word("Café", "en"), "cafe")
        self.assertEqual(norm_word("naïve", "en"), "naive")

    def test_repeated_characters_collapse(self) -> None:
        self.assertEqual(norm_word("ohhh", "ms"), "oh")
        self.assertEqual(norm_word("yeahhh", "en"), "yeah")
        self.assertEqual(norm_word("dirimuuu", "ms"), "dirimu")

    def test_unknown_language_uses_unicode_fallback(self) -> None:
        self.assertEqual(norm_word("Café", "fr"), "cafe")
        self.assertEqual(norm_word("Straße", "de"), "strasse")

    def test_similarity(self) -> None:
        self.assertEqual(sim("dirimu", "dirimu"), 1.0)
        self.assertGreaterEqual(sim("menghampiri", "menghampir"), 0.85)
        self.assertLess(sim("abc", "xyz"), 0.2)

    def test_tokenize_cjk_and_mixed(self) -> None:
        self.assertEqual(tokenize_line("hello world"), ["hello", "world"])
        self.assertEqual(tokenize_line("你好世界"), ["你", "好", "世", "界"])
        self.assertEqual(tokenize_line("hello世界"), ["hello", "世", "界"])
        self.assertEqual(tokenize_line("don't stop"), ["don't", "stop"])
        # Korean is kept as word-level tokens in this fallback.
        self.assertEqual(tokenize_line("사랑해"), ["사랑해"])

    def test_smule_wrap_optimal_splits(self) -> None:
        self.assertEqual(
            smule_wrap("alpha bravo charlie delta echo foxtrot golf", 40),
            ["alpha bravo charlie", "delta echo foxtrot golf"],
        )
        self.assertEqual(
            smule_wrap("alpha bravo charlie delta echo foxtrot golf hotel india juliet", 40),
            ["alpha bravo charlie delta echo", "foxtrot golf hotel india juliet"],
        )

    def test_smule_wrap_short_and_long_tokens(self) -> None:
        self.assertEqual(smule_wrap("short line", 40), ["short line"])
        self.assertEqual(smule_wrap("", 40), [])
        long_word = "a" * 95
        chunks = smule_wrap(long_word, 40)
        self.assertEqual(chunks, ["a" * 40, "a" * 40, "a" * 15])
        for chunk in chunks:
            self.assertTrue(line_fits_smule(chunk, 40))

    def test_smule_wrap_respects_utf16_length(self) -> None:
        # Each emoji is 2 UTF-16 code units.
        text = " ".join(["😀" * 10, "😀" * 10, "😀" * 10])
        chunks = smule_wrap(text, 40)
        self.assertEqual(len(chunks), 3)
        for chunk in chunks:
            self.assertTrue(line_fits_smule(chunk, 40))

    def test_custom_aliases_with_bom_and_language_map(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "aliases.json"
            # utf-8-sig BOM is common when files are saved by Windows tools.
            path.write_text(
                json.dumps({"ms": {"xde": "tidak", "akuu": "aku"}}),
                encoding="utf-8-sig",
            )
            aliases = load_custom_aliases(path, "ms")
            self.assertEqual(aliases.get("xde"), "tak")
            self.assertEqual(aliases.get("akuu"), "aku")
            merged = build_aliases("ms", path)
            self.assertEqual(merged.get("yg"), "yang")
            self.assertEqual(merged.get("xde"), "tak")
            # A different language should not pick up the ms-specific map.
            self.assertEqual(load_custom_aliases(path, "en"), {})


if __name__ == "__main__":
    unittest.main()
