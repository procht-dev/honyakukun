"""
Anti-hallucination, deduplication, and sanitization filters for Project Honyakukun.
Scrubs repetitive looping phrases, consecutive duplicates, degenerate LLM loops,
and formatting artifacts from Japanese ASR and English translation outputs.
"""

import re
from typing import Optional

# Known Whisper hallucination phrases emitted during non-speech music or silence
JA_HALLUCINATION_BLACKLIST = [
    r"ご視聴(?:ありがとう|いただき)",
    r"チャンネル登録",
    r"高評価",
    r"次回も",
    r"最後までご覧",
    r"ベルマーク",
]

EN_HALLUCINATION_BLACKLIST = [
    r"thank you for watching",
    r"please subscribe",
    r"like and subscribe",
    r"subtitles by",
    r"translated by",
    r"see you next time",
    r"thanks for watching",
    r"all rights reserved",
]

# Legitimate Japanese 2-character reduplications (畳語) and onomatopoeia
JA_REDUPLICATION_WHITELIST = {
    "いよいよ", "だんだん", "まだまだ", "ギリギリ", "ドキドキ", "そろそろ", "ますます",
    "キラキラ", "ワクワク", "ニコニコ", "ペラペラ", "バタバタ", "とうとう", "わざわざ",
    "モグモグ", "フワフワ", "イライラ", "バラバラ", "ボロボロ", "どんどん", "メキメキ",
    "ピカピカ", "ウロウロ", "うろうろ", "ぶらぶら", "ブラブラ", "ぐずぐず", "グズグズ",
    "すらすら", "ひそひそ", "ヒソヒソ", "べたべた", "ベタベタ", "ぼろぼろ", "ばらばら",
    "めきめき", "わくわく", "にこにこ", "ぺらぺら", "ばたばた", "ぎりぎり", "どきどき",
    "きらきら", "ふわふわ", "いらいら", "もぐもぐ", "ぴかぴか", "時々", "度々", "各々",
    "様々", "日毎", "早々", "元々", "別々", "次々", "代々", "段々", "益々", "我々",
    "少々", "点々", "堂々", "散々", "重々", "年々", "月々", "方々", "所々", "隅々",
    "日々", "木々", "島々", "国々", "村々", "町々", "家々", "人人", "人々", "神々",
}


def clean_translation_text(text: str) -> str:
    """
    Sanitizes raw LLM translation output:
    - Strips markdown code fences (```markdown, ```json, ````, etc.) globally.
    - Strips meta prefixes ('Translation:', 'English:', 'Subtitles:', 'English (Strict Grammar):', etc.).
    - Strips surrounding quotes (', ", “”, 「」, 『』).
    - Strips bracketed and parenthetical translator/sound notes.
    - Collapses extraneous whitespace.
    """
    if not text:
        return ""
    text = text.strip()

    # 1. Strip markdown code fences globally (3 or more backticks with optional language tag)
    text = re.sub(r"```+[a-zA-Z0-9_-]*\s*\n?", "", text)
    text = re.sub(r"\n?\s*```+", "", text)
    text = text.strip()

    # 2. Iteratively strip prefixes, quotes, and parenthetical notes
    prefix_patterns = [
        r"^(?:(?:Here is the )?(?:English )?(?:translation|subtitle|subtitles|subttl|punchy_translation))(?:\s*[\(\[][^\)\]]*[\)\]])?\s*[:：\-–—]\s*",
        r"^(?:Translation|English|Subtitle|Subtitles|SUBTTL|punchy_translation|JA|EN|FLAWED_EN)(?:\s*[\(\[][^\)\]]*[\)\]])?\s*[:：\-–—]\s*",
        r"^(?:In English)(?:\s*[\(\[][^\)\]]*[\)\]])?\s*[:：\-–—]\s*",
    ]
    quote_pairs = [('"', '"'), ("'", "'"), ('“', '”'), ('「', '」'), ('『', '』')]

    for _ in range(4):
        prev = text
        # Strip prefixes
        for pattern in prefix_patterns:
            text = re.sub(pattern, "", text, flags=re.IGNORECASE).strip()

        # Strip surrounding quotes
        for q_start, q_end in quote_pairs:
            if text.startswith(q_start) and text.endswith(q_end) and len(text) >= len(q_start) + len(q_end):
                text = text[len(q_start):-len(q_end)].strip()

        # Strip parenthetical or bracketed notes (including nested/sound effects)
        text = re.sub(
            r"\s*[\(\[](?:(?:TL\s*)?Note|Translator|shocked|whispering|unintelligible|intelligible|screaming|crying|gasping|coughing|applause|music|note|laughs?|sighs?|failed)[^()\[\]]*[\)\]]",
            "",
            text,
            flags=re.IGNORECASE
        ).strip()

        if text == prev:
            break

    # 3. Collapse whitespace
    text = re.sub(r"[ \t]+", " ", text).strip()
    return text


# Provide clean_translation as an alias for consistency across components
clean_translation = clean_translation_text


def deduplicate_japanese_repeats(text: str, max_char_repeats: int = 2) -> str:
    """
    Scrub repetitive Japanese characters and looping phrases from ASR:
    - Replaces consecutive identical characters repeated >= 3 times with max_char_repeats.
      e.g. 'ああああああ' -> 'ああ'
    - Replaces repeated 3-8 character phrases occurring >= 2 times with a single instance.
      e.g. 'ありがとうありがとうありがとう' -> 'ありがとう'
      e.g. 'ちょっと待ってちょっと待って' -> 'ちょっと待って'
      e.g. '何これ何これ何これ' -> '何これ'
    - For 2-character sequences:
      * Preserves legitimate 2-character reduplications/onomatopoeia occurring exactly twice
        (e.g. 'いよいよ', 'だんだん', 'まだまだ', 'ギリギリ', 'ドキドキ', 'そろそろ', 'ますます', 'キラキラ').
      * Collapses 2-character sequences only when repeated >= 3 times (e.g. 'これこれこれ' -> 'これ').
      * For whitelisted reduplications repeated >= 3 times (e.g. 'まだまだまだまだまだまだ'),
        collapses back to the legitimate 2-unit pair ('まだまだ').
    """
    if not text:
        return ""
    text = text.strip()

    # 1. Single character repeated >= 3 times -> max_char_repeats
    rep_repl = r"\1" * max_char_repeats
    text = re.sub(r"(.)\1{2,}", rep_repl, text)

    # 2. 3-to-8 character phrases repeated >= 2 times consecutively
    # Run multiple passes to handle overlapping or cascading phrase repetitions
    for _ in range(3):
        text = re.sub(r"(.{3,8}?)\1+", r"\1", text)

    # 3. 2-character sequences repeated >= 3 times consecutively
    def _collapse_2char_repeats(match: re.Match) -> str:
        two_char = match.group(1)
        redup = two_char + two_char
        if redup in JA_REDUPLICATION_WHITELIST:
            return redup
        return two_char

    for _ in range(3):
        text = re.sub(r"(.{2})\1{2,}", _collapse_2char_repeats, text)

    return text.strip()


def deduplicate_english_repeats(text: str) -> str:
    """
    Scrub repetitive English words, sentences, and phrase loops:
    - Repeated single words: 'no no no no' -> 'no' (requires >= 3 repeats; preserves legitimate pairs like 'that that', 'had had', 'bye bye', 'so so')
    - Repeated sentences: 'Thank you. Thank you. Thank you.' -> 'Thank you.' (ReDoS-safe bounded regex)
    - Repeated phrases: 'What are you doing? What are you doing?' -> 'What are you doing?'
    """
    if not text:
        return ""
    text = text.strip()

    # 1. Single words repeated >= 3 times: 'no no no' -> 'no', 'no, no, no' -> 'no'
    # Must run before phrase matching so 'no no no no' collapses to 'no' instead of 'no no'
    text = re.sub(r"\b([a-zA-Z0-9]+)(?:[\s,.…-]+\1){2,}\b", r"\1", text, flags=re.IGNORECASE)

    # 2. Sentences repeated >= 2 times: 'Thank you. Thank you. Thank you.' -> 'Thank you.'
    # Length-bounded to 200 chars to prevent ReDoS catastrophic backtracking on unpunctuated text
    if any(p in text for p in ('.', '!', '?')):
        text = re.sub(r"([^.!?\n]{1,200}[.!?])(?:\s*\1)+", r"\1", text, flags=re.IGNORECASE)

    # 3. Phrases repeated >= 2 times: 'What are you doing? What are you doing?'
    # Multi-word phrases with at least one space, bounded length
    text = re.sub(r"(\b[a-zA-Z0-9\',-]+\s+[a-zA-Z0-9 \',-]{1,50}\b)(?:\s+\1)+", r"\1", text, flags=re.IGNORECASE)

    return text.strip()


def is_hallucination_loop(text: str, threshold: float = 0.40) -> bool:
    """
    Detects degenerate repetition loops where unique tokens are sparse.
    If an utterance has >= 8 words and unique token ratio is below threshold,
    it indicates a degenerate generation failure.
    """
    words = text.split()
    if len(words) >= 8:
        unique_ratio = len(set(words)) / len(words)
        if unique_ratio < threshold:
            return True
    return False


def is_hallucination_blacklist(text: str, lang: str = "ja") -> bool:
    """
    Checks if text contains known Whisper music/silence hallucination artifacts.
    """
    patterns = JA_HALLUCINATION_BLACKLIST if lang == "ja" else EN_HALLUCINATION_BLACKLIST
    text_lower = text.lower()
    for pat in patterns:
        if re.search(pat, text_lower, flags=re.IGNORECASE):
            return True
    return False
