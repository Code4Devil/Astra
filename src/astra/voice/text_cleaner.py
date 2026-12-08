"""
Text Normalization for Speech Synthesis & Dictation in Astra 2.0.

Provides:
- clean_for_speech(): Normalizes markdown/code/urls into speakable English for TTS.
- clean_dictation(): Cleans up raw Whisper STT into natural, polished typed text.
  Strips filler words ('ums/uhs'), handles self-corrections ('about ten, actually fifteen'),
  converts spoken punctuation and formatting ('period', 'new line', 'bullet point').
"""

from __future__ import annotations

import re


def clean_for_speech(raw_text: str) -> str:
    """
    Normalizes arbitrary markdown and technical LLM output into speakable English.
    """
    if not raw_text:
        return ""

    # 1. Replace multi-line code blocks with spoken summary
    text = re.sub(r"```[\s\S]*?```", " Code block omitted. ", raw_text)

    # 2. Strip inline backticks: `variable` -> variable
    text = re.sub(r"`([^`]+)`", r"\1", text)

    # 3. Strip markdown hyperlinks: [label](url) -> label
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)

    # 4. Replace bare URLs with "link"
    text = re.sub(r"https?://\S+", " link ", text)

    # 5. Strip decorative symbols and markdown formatting characters
    text = re.sub(r"[◈•*#~_◆⌥➤=\-\|\+]", " ", text)

    # 6. Normalize quotes and brackets
    text = re.sub(r"[\{\}\[\]\(\)]", " ", text)

    # 7. Collapse repeated whitespace and trim
    return re.sub(r"\s+", " ", text).strip()


def extract_crux(raw_text: str) -> str:
    """
    Extracts the conversational spoken crux from a detailed markdown AI response.
    Short responses remain untouched. Long responses with lists, headers, or code
    are summarized into a crisp 1-2 sentence spoken core, while leaving the full
    response available for expanding on screen.
    """
    if not raw_text:
        return ""
    text = raw_text.strip()
    lines = [l.strip() for l in text.split("\n") if l.strip()]

    # If already a short conversational reply (<= 2 lines, no markdown lists or code), return directly
    if len(lines) <= 2 and not any(l.startswith(("*", "-", "#", "```", "1.", "2.")) for l in lines) and len(text) < 180:
        return text

    intro_lines = []
    items = []
    has_code = "```" in text

    for line in lines:
        if line.startswith("```"):
            break
        # Match top-level items or section headers e.g. **1. The Pursuit of Happyness** or * **Whiplash**
        m = re.match(r"^[\*\#\d\.\s-]*\*{0,2}([A-Za-z0-9\s,\'\":\-]+?)\*{0,2}(?:\s*\(.*?\))?$", line)
        if m:
            candidate = m.group(1).strip()
            cleaned = re.sub(r"^\d+\.\s*", "", candidate).strip().rstrip(":")
            skip_words = (
                "the crux", "why it inspires", "overview", "note", "summary",
                "key takeaway", "pros", "cons", "here are", "example",
            )
            if cleaned.lower() not in skip_words and 2 < len(cleaned) < 45 and not cleaned.lower().startswith("here "):
                if cleaned not in items:
                    items.append(cleaned)
        elif not line.startswith(("#", "**", "*", "-")) and not items:
            intro_lines.append(line)

    intro = " ".join(intro_lines).strip()
    intro = re.sub(r"[:\s]+$", "", intro)

    if has_code and not items:
        if intro:
            return f"{intro}. Check the full answer below to view the code."
        return "I prepared the script for you. Check the full answer below to view the code."

    if items:
        items_summary = ", ".join(items[:3])
        if len(items) > 3:
            items_summary += ", and more"
        if intro:
            return f"{intro}: {items_summary}."
        return f"Here are a few options: {items_summary}."

    if intro:
        sents = re.split(r"(?<=[.!?])\s+", intro)
        return " ".join(sents[:2]).strip()

    first = lines[0] if lines else text
    return re.sub(r"[*#`_]", "", first).strip()


def clean_dictation(raw_text: str) -> str:
    """
    Smart Dictation Post-Processing (Nixi-style).

    - Removes filler words ('um', 'uh', 'er', 'ah', 'umm', 'uhh')
    - Handles self-corrections:
        * 'about ten, actually fifteen' -> 'about fifteen'
        * 'call Dave scratch that call Sarah' -> 'call Sarah'
    - Transforms spoken formatting:
        * 'new line' -> '\\n'
        * 'new paragraph' -> '\\n\\n'
        * 'bullet point' / 'bullet' -> '\\n• '
    - Converts spoken punctuation:
        * 'period' -> '.'
        * 'comma' -> ','
        * 'question mark' -> '?'
        * 'exclamation mark/point' -> '!'
        * 'colon' -> ':'
        * 'semicolon' -> ';'
    - Properly capitalizes sentences and bullet items.
    """
    if not raw_text:
        return ""

    text = raw_text.strip()

    # 1. Spoken formatting commands
    text = re.sub(r"(?i)\b(?:new\s*paragraph)\b", "\n\n", text)
    text = re.sub(r"(?i)\b(?:new\s*line)\b", "\n", text)
    text = re.sub(r"(?i)\b(?:bullet\s*points?|bullet)\b", "\n• ", text)

    # 2. Spoken punctuation commands
    text = re.sub(r"(?i)\s*\b(?:period|full\s*stop)\b", ".", text)
    text = re.sub(r"(?i)\s*\bcomma\b", ",", text)
    text = re.sub(r"(?i)\s*\bquestion\s*mark\b", "?", text)
    text = re.sub(r"(?i)\s*\bexclamation\s*(?:mark|point)\b", "!", text)
    text = re.sub(r"(?i)\s*\bcolon\b", ":", text)
    text = re.sub(r"(?i)\s*\bsemi\s*colon\b", ";", text)

    # 3. Spoken self-corrections
    # "call Dave scratch that call Sarah" -> "call Sarah"
    p_scratch = re.compile(r"(\b\w+\s+\w+)\s*,?\s*scratch\s*that\s+(\w+\s+\w+|\w+)", re.IGNORECASE)
    text = p_scratch.sub(r"\2", text)
    text = re.sub(r"(?i)\bscratch\s*that\b\s*", "", text)

    # "about ten, actually fifteen" -> "fifteen"
    # "meeting at two wait three" -> "three"
    p_corr = re.compile(
        r"(\b\w+)\s*,?\s*(?:actually,?\s*make\s*that|actually|wait,?\s*make\s*that|wait)\s+(\w+)",
        re.IGNORECASE,
    )
    for _ in range(3):
        if not p_corr.search(text):
            break
        text = p_corr.sub(r"\2", text)

    # 4. Strip filler words
    text = re.sub(r"(?i)\b(?:um|uh|er|ah|umm|uhh)\b[,.]?\s*", "", text)

    # 5. Fix punctuation spacing
    text = re.sub(r"\s+([,.:;?!])", r"\1", text)
    text = re.sub(r"([,.:;?!])(?=[A-Za-z0-9])", r"\1 ", text)

    # 6. Capitalize sentence beginnings and bullet items
    lines = text.split("\n")
    cleaned_lines = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            cleaned_lines.append("")
            continue

        is_bullet = stripped.startswith("• ")
        content = stripped[2:].strip() if is_bullet else stripped

        # Capitalize after sentence terminators
        def _cap(m: re.Match) -> str:
            return m.group(1) + m.group(2).upper()

        content = re.sub(r"(^|[.?!]\s+)([a-z])", _cap, content)
        if content and content[0].islower():
            content = content[0].upper() + content[1:]

        if is_bullet:
            cleaned_lines.append(f"• {content}")
        else:
            cleaned_lines.append(content)

    res = "\n".join(cleaned_lines).strip()
    return re.sub(r"[ \t]+", " ", res)

