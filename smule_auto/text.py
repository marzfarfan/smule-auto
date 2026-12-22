"""Language-aware text normalization, tokenization, and Smule line wrapping."""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

# These maps only affect matching between supplied lyrics and ASR output.
# Displayed/saved lyrics always keep the supplied spelling.
_MALAY_INDONESIAN_ALIASES: dict[str, str] = {
    # function words and common short forms
    "tak": "tak",
    "tidak": "tak",
    "takde": "tak",
    "gak": "tak",
    "nggak": "tak",
    "ngga": "tak",
    "enggak": "tak",
    "gk": "tak",
    "kagak": "tak",
    "yg": "yang",
    "dgn": "dengan",
    "dg": "dengan",
    "tuk": "untuk",
    "utk": "untuk",
    "tp": "tapi",
    "tapi": "tapi",
    "namunku": "namun",
    "namun": "namun",
    "relaku": "rela",
    "terima": "terima",
    "kah": "kah",
    "ku": "ku",
    "kau": "kau",
    "aku": "aku",
    "saya": "saya",
    "udah": "sudah",
    "sdh": "sudah",
    "blm": "belum",
    "belom": "belum",
    "skrg": "sekarang",
    "skrng": "sekarang",
    "krn": "karena",
    "karna": "karena",
    "karena": "karena",
    "smua": "semua",
    "aja": "saja",
    "dpt": "dapat",
    "dapet": "dapat",
    "tlh": "telah",
    "jgn": "jangan",
    "jg": "juga",
    "bgt": "banget",
    "banget": "sangat",
    "bikin": "buat",
    "denger": "dengar",
    "liat": "lihat",
    "gimana": "bagaimana",
    "gmn": "bagaimana",
    "knp": "kenapa",
    "ntar": "nanti",
    "dah": "sudah",
    "tuh": "itu",
    "gitu": "begitu",
    "gtu": "begitu",
    "gini": "begini",
    "gni": "begini",
    "emang": "memang",
    "memang": "memang",
    "kalo": "kalau",
    "kalau": "kalau",
    "kl": "kalau",
    "klo": "kalau",
    "sama": "sama",
    "sma": "sama",
    "sperti": "seperti",
    "seperti": "seperti",
    "dun": "dunia",
    "dunia": "dunia",
    # vocables / spelling variants
    "oh": "oh",
    "ohh": "oh",
    "ooh": "oh",
    "ohhh": "oh",
    "yeah": "yeah",
    "yeh": "yeah",
    "ya": "yeah",
    "yah": "yeah",
    "emm": "em",
    "em": "em",
    "eh": "eh",
    "ah": "ah",
    "aah": "ah",
    "uh": "uh",
    "hmm": "hm",
    "hm": "hm",
}

_ENGLISH_ALIASES: dict[str, str] = {
    "gonna": "going",
    "wanna": "want",
    "gotta": "got",
    "cause": "because",
    "cuz": "because",
    "coz": "because",
    "til": "until",
    "till": "until",
    "em": "them",
    "yeah": "yeah",
    "yeh": "yeah",
    "ya": "yeah",
    "yah": "yeah",
    "oh": "oh",
    "ohh": "oh",
    "ooh": "oh",
    "ah": "ah",
    "aah": "ah",
    "uh": "uh",
    "hmm": "hm",
    "hm": "hm",
    "lemme": "let",
    "gimme": "give",
    "kinda": "kind",
    "sorta": "sort",
    "ain't": "aint",
    "cannot": "cant",
}

_MALAY_CODES = {"ms", "msa", "may", "zsm", "id", "ind"}
_ENGLISH_CODES = {"en", "eng"}

_CJK_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_TOKEN_RE = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)*", re.UNICODE)


def _fold(text: str) -> str:
    """Unicode-fold text and remove accents from Latin letters only.

    Non-Latin combining marks (Arabic harakat, Devanagari matras, etc.) are
    retained because they can be semantically significant.
    """
    s = unicodedata.normalize("NFKD", text).casefold()
    out: list[str] = []
    prev_latin = False
    for ch in s:
        cat = unicodedata.category(ch)
        if cat.startswith("M"):
            if not prev_latin:
                out.append(ch)
        else:
            out.append(ch)
            prev_latin = "LATIN" in unicodedata.name(ch, "")
    return "".join(out)


def _basic_norm(word: str) -> str:
    """Fold, drop punctuation, keep Unicode letters/digits/marks, collapse runs."""
    folded = _fold(word)
    out: list[str] = []
    for ch in folded:
        cat = unicodedata.category(ch)
        if cat[0] in ("L", "N", "M"):
            out.append(ch)
    s = "".join(out)
    s = re.sub(r"(.)\1{2,}", r"\1", s)
    return s


def _normalize_alias_map(mapping: dict[str, Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in mapping.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        k = _basic_norm(key)
        v = _basic_norm(value)
        if k and v:
            result[k] = v
    return result


@lru_cache(maxsize=None)
def _builtin_aliases(language: str) -> dict[str, str]:
    code = (language or "").lower().replace("_", "-").split("-")[0]
    if code in _MALAY_CODES:
        return _normalize_alias_map(_MALAY_INDONESIAN_ALIASES)
    if code in _ENGLISH_CODES:
        return _normalize_alias_map(_ENGLISH_ALIASES)
    return {}


def load_custom_aliases(path: str | Path | None, language: str) -> dict[str, str]:
    """Load an optional job-level aliases.json.

    Supported shapes:
      {"word": "canonical", ...}
      {"aliases": {"word": "canonical", ...}}
      {"ms": {"word": "canonical", ...}, "en": {...}}
    """
    if not path:
        return {}
    p = Path(path)
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    if isinstance(raw.get("aliases"), dict):
        raw = raw["aliases"]
    code = (language or "").lower().replace("_", "-").split("-")[0]
    if code in raw and isinstance(raw[code], dict):
        raw = raw[code]
    mapped = _normalize_alias_map(raw)
    builtin = _builtin_aliases(language or "ms")
    return {k: builtin.get(v, v) for k, v in mapped.items()}


def build_aliases(language: str = "ms", extra_path: str | Path | None = None) -> dict[str, str]:
    aliases = dict(_builtin_aliases(language or "ms"))
    aliases.update(load_custom_aliases(extra_path, language or "ms"))
    return aliases


def norm_word(word: str, language: str = "ms", aliases: dict[str, str] | None = None) -> str:
    """Normalize one lyric/ASR word for matching."""
    base = _basic_norm(word)
    if not base:
        return ""
    table = aliases if aliases is not None else _builtin_aliases(language or "ms")
    return table.get(base, base)


def sim(a: str, b: str) -> float:
    """Similarity between two normalized words, in [0, 1]."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(a) >= 4 and len(b) >= 4 and (a.startswith(b) or b.startswith(a)):
        return 0.85
    return difflib.SequenceMatcher(None, a, b).ratio()


def tokenize_line(line: str) -> list[str]:
    """Tokenize a lyric line for alignment.

    Word-spaced languages use words. CJK ideographs/kana are split into
    individual characters as a best-effort bonus mode; Korean stays word-based.
    """
    tokens: list[str] = []
    for match in _TOKEN_RE.finditer(line or ""):
        word = match.group(0)
        if _CJK_RE.search(word):
            buf: list[str] = []
            for ch in word:
                if _CJK_RE.match(ch):
                    if buf:
                        tokens.append("".join(buf))
                        buf = []
                    tokens.append(ch)
                else:
                    buf.append(ch)
            if buf:
                tokens.append("".join(buf))
        else:
            tokens.append(word)
    return tokens


def _chunk_long_text(text: str, max_chars: int) -> list[str]:
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for ch in text:
        clen = len(ch.encode("utf-16-le")) // 2
        if cur and cur_len + clen > max_chars:
            chunks.append("".join(cur))
            cur = []
            cur_len = 0
        cur.append(ch)
        cur_len += clen
    if cur:
        chunks.append("".join(cur))
    return chunks


def smule_wrap(text: str, max_chars: int = 40) -> list[str]:
    """Reproduce Smule's optimal word-wrap used by its lyric editor.

    Minimizes the sum of squared slack (max_chars - line_length)^2 over lines,
    counting spaces inside a line and using JavaScript/UTF-16 length semantics.
    Returns a list of chunks; a line already fitting in max_chars is returned
    unchanged as a single chunk.
    """
    max_chars = max(1, int(max_chars))
    words = (text or "").split()
    if not words:
        return []
    if len(words) == 1:
        word = words[0]
        if len(word.encode("utf-16-le")) // 2 <= max_chars:
            return [word]
        return _chunk_long_text(word, max_chars)

    lengths = [len(w.encode("utf-16-le")) // 2 for w in words]
    if any(length > max_chars for length in lengths):
        # Rare mixed-script edge case (e.g. a very long URL-like token). Use a
        # greedy pass and split oversized tokens by character.
        chunks: list[str] = []
        cur: list[str] = []
        cur_len = 0
        for word, length in zip(words, lengths):
            if length > max_chars:
                if cur:
                    chunks.append(" ".join(cur))
                    cur, cur_len = [], 0
                chunks.extend(_chunk_long_text(word, max_chars))
                continue
            add = length + (1 if cur else 0)
            if cur and cur_len + add > max_chars:
                chunks.append(" ".join(cur))
                cur, cur_len = [word], length
            else:
                cur.append(word)
                cur_len += add
        if cur:
            chunks.append(" ".join(cur))
        return chunks

    n = len(words)
    prefix = [0] * (n + 1)
    for i, length in enumerate(lengths, 1):
        prefix[i] = prefix[i - 1] + length

    inf = 10**18
    cost = [0] + [inf] * n
    prev = [0] * (n + 1)
    for j in range(1, n + 1):
        for i in range(j):
            line_len = prefix[j] - prefix[i] + (j - i - 1)
            if line_len > max_chars:
                continue
            c = cost[i] + (max_chars - line_len) ** 2
            if c < cost[j]:
                cost[j] = c
                prev[j] = i

    if cost[n] >= inf:
        # Should not happen because oversized tokens were handled above.
        return _chunk_long_text(" ".join(words), max_chars)

    chunks: list[str] = []
    j = n
    while j > 0:
        i = prev[j]
        chunks.append(" ".join(words[i:j]))
        j = i
    chunks.reverse()
    return chunks


def wrap_for_smule(text: str, max_chars: int = 40) -> list[str]:
    return smule_wrap(text, max_chars)


def line_fits_smule(text: str, max_chars: int = 40) -> bool:
    return len(text.encode("utf-16-le")) // 2 <= max_chars
