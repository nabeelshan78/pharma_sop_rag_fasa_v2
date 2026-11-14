import re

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
