"""Reads issue comments for signs that an issue is taken or not open for work.

Phrasing varies, so these are heuristics. They lean toward saying "taken": skipping a free issue
costs little, while duplicating someone's work wastes their time and yours.
"""

import re

_DO = r"(?:work|tak|tackl|pick|fix|implement|submit|open|send|creat|contribut|investigat|start)"
# Up to three words such as "would really", but never a negation: "I am not working on this".
_WORDS = r"(?: (?!not\b|no\b|never\b)[\w']+){0,3}"
_PR = r"(?:#\d+|\bprs?\b|\bpull requests?\b|/pull/\d+)"
_OPENED = (
    r"(?:\bi(?:'ve| have)?(?: (?!not\b|never\b)[\w']+)? |^)"
    r"(?:opened|submitted|raised|created|sent|put up)\b"
)

_CLAIM = re.compile(
    rf"\bi(?:'d| would){_WORDS} (?:like|love|happy|glad) to\b(?! (?:ask|know|hear)).{{0,30}}\b{_DO}"
    rf"|(?:^|[,.!] ?)(?:would )?(?:love|happy|glad) to {_DO}"
    rf"|\bi(?:'m| am){_WORDS} (?:happy|glad|willing|going) to\b.{{0,20}}\b{_DO}"
    rf"|\bi(?:'m| am|'ve been| have been){_WORDS} (?:working on|picking|taking|tackling"
    r"|implementing|fixing|looking into (?:this|it)|on it\b)"
    rf"|(?:\bi(?:'m| am|'d be| would be){_WORDS} |^)interested (?:in|to)"
    rf" (?:{_DO}\w*|this (?:issue|one|task))"
    rf"|\bi(?:'ll| will| can| want to| plan to){_WORDS} (?:take (?!a look)|work on|pick|submit"
    r"|open|send|fix|implement|create|attempt|tackle|look into (?:this|it))\b"
    r"|\b(?:can|could|may) i (?:please )?(?:take|work on|pick|be assigned)"
    r"|\bpossible for me to (?:take|work|pick)"
    r"|\bassign (?:this |it )?(?:issue )?to me\b|\bassign me\b|^/(?:assign|take)\b"
    r"|(?:^|[.!] )(?:taking|picking|claiming) (?:this|it)\b"
    r"|(?<!anyone )(?<!anybody )(?<!nobody is )(?<!not )\bworking on (?:a |the )?(?:fix|pr|patch)\b"
    rf"|{_OPENED}.{{0,60}}{_PR}"
    r"|\bthank(?:s| you) for (?:picking|taking) (?:this|it)\b",
    re.IGNORECASE | re.MULTILINE,
)
_OPENED_LINE = re.compile(rf"{_OPENED}.*", re.IGNORECASE | re.MULTILINE)
_NUMBER = re.compile(r"(?:(?<![\w/])#|/pull/)(\d+)")
_HOLD = re.compile(
    r"\b(?:is|are|still|currently|put(?:ting)?(?: this| it)?) on hold\b"
    r"|\b(?:not|isn't|once|until)\b.{0,60}\b(?:ready|open|opened) for contributions?\b"
    r"|\b(?:core )?team (?:will|is going to) (?:take|handle|fix|do|work on|own)\b"
    r"|\bwe(?:'ll| will|'re| are) (?:handling|handle|fixing|fix|working on|work on) (?:this|it)\b"
    r"|\b(?:won't|will not|can't) assign (?:people|anyone|this)\b"
    r"|\bbefore (?:someone|anyone) (?:self-assigns|starts to work)\b",
    re.IGNORECASE,
)


def is_claim(text: str) -> bool:
    """Whether a comment sounds like someone taking the issue or already working on it."""
    return _CLAIM.search(_own_words(text)) is not None


def is_hold(text: str) -> bool:
    """Whether a comment says the issue is not open for outside work right now."""
    return _HOLD.search(_own_words(text)) is not None


def opened_prs(text: str) -> set[int]:
    """Numbers the commenter says they opened. Some may be issues, so check them against PRs."""
    lines = _OPENED_LINE.findall(_own_words(text))
    return {int(number) for line in lines for number in _NUMBER.findall(line)}


def _own_words(text: str) -> str:
    # Quoted lines repeat other people's words.
    lines = (line.strip() for line in text.splitlines() if not line.startswith(">"))
    return "\n".join(lines).replace("\N{RIGHT SINGLE QUOTATION MARK}", "'")
