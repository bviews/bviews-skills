"""Host-authored text that must not earn human typing time."""
import re


_UI_NOTE = re.compile(
    r'^\[UI language\] System note appended each turn\..*?'
    r'Only user-facing error reports must use the interface language\.\s*', re.S)
_BACKGROUND_PREFIXES = (
    'Generate a concise title for the user message below.',
    'Generate a concise title for the conversation below.',
    'The following is the Codex agent history',
)


def strip_host_text(text):
    text = _UI_NOTE.sub('', text.lstrip())
    return re.sub(r'<system-reminder>.*?</system-reminder>', '', text, flags=re.S).strip()


def is_background_prompt(text):
    return strip_host_text(text).startswith(_BACKGROUND_PREFIXES)
