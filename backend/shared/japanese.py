"""Keep original lines when a translation is not present."""
import re

JP_TEXT_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")


def japanese_lines(text: str) -> str:
    if not text:
        return ""
    segments = [segment.strip() for segment in text.splitlines() if segment.strip()]
    japanese_segments = [segment for segment in segments if JP_TEXT_RE.search(segment)]
    if japanese_segments:
        return "\n".join(japanese_segments)
    return text.strip()
