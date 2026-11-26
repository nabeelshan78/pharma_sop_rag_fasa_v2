import re

# ---------------------------------------------------------------------------
# Section-title leader lines (citation display)
# ---------------------------------------------------------------------------
# A "leader line" is the horizontal line that table-of-contents style text uses
# between a heading and its page number, e.g.  "10 Riferimenti ____________ 23"
# or "Scopo ............ 4" or "Scopo ———————— 4".
# One leader character: underscore, dot, hyphen, equals, middle dot, ellipsis,
# Unicode hyphens/dashes (U+2010–U+2015), overline, bullet operator,
# horizontal line extension, box-drawing horizontals, dashed/wavy low lines,
# fullwidth low line.
_LEADER_CHAR = r"[_.\-=·‥…‐-―‾∙⎯─━﹍-﹏＿]"
# A run of 3+ leader characters (optionally separated by up to 2 spaces, as in ". . . .").
_LEADER_RUN = re.compile(rf"(?:{_LEADER_CHAR}[ \t ]{{0,2}}){{3,}}")


def clean_section_title(title):
    """
    Removes table-of-contents leader lines (runs of 3+ underscores, dots or dashes)
    from a section title for display. ONLY the leader line is removed — every other
    character is kept, including any text or page number after it:
        "R ______________ 23"            ->  "R 23"
        "Riferimenti ........ pag. 23"   ->  "Riferimenti pag. 23"
        "Scopo ______ e campo"           ->  "Scopo e campo"

    - Titles WITHOUT such a run are returned exactly as they are (no change at all).
    - Each leader run is replaced by a single space; surrounding whitespace is tidied.
    - Returns "" if nothing but the leader line was present (callers fall back to
      their own default label). Non-string values are returned unchanged.
    """
    if not isinstance(title, str) or not _LEADER_RUN.search(title):
        return title

    cleaned = _LEADER_RUN.sub(" ", title)
    return re.sub(r"\s+", " ", cleaned).strip()


def clean_llm_response(text: str) -> str:
    """
    Sanitizes the LLM response by stripping out hallucinated prompt artifacts.
    """
    if not text:
        return text

    # 1. Remove [CITATION_ID_TO_USE: [Source X]] completely, keeping only [Source X]
    # This matches `[CITATION_ID_TO_USE: [Source X]]` or `[CITATION_ID_TO_USE: Source X]`
    # and replaces it with `[Source X]`
    text = re.sub(r'\[?CITATION_ID_TO_USE:\s*(\[?Source\s+\d+\]?)\]?', r'\1', text, flags=re.IGNORECASE)

    # 2. Remove loose `CITATION_ID_TO_USE:` strings that might appear anywhere
    text = re.sub(r'CITATION_ID_TO_USE:\s*', '', text, flags=re.IGNORECASE)

    # 4. Strip out sentences where the AI makes assumptions or inferences, even if forbidden
    # Example: "Therefore, it can be inferred that CAPA procedures are related..."
    inference_patterns = [
        r'Therefore,\s*it\s*can\s*be\s*inferred\s*that.*?(\.|$)',
        r'It\s*can\s*be\s*assumed\s*that.*?(\.|$)',
        r'This\s*suggests\s*that.*?(\.|$)',
        r'This\s*implies\s*that.*?(\.|$)'
    ]
    for pattern in inference_patterns:
        text = re.sub(pattern, '', text, flags=re.IGNORECASE)

    # 5. Remove hallucinated empty sources e.g. `[Source ]` or `[]`
    text = re.sub(r'\[Source\s*\]', '', text, flags=re.IGNORECASE)
    
    # 6. Collapse multiple spaces into one space, but preserve newlines
    # This cleans up any lingering spaces left by the removals
    text = re.sub(r'[ \t]+', ' ', text)

    return text.strip()
