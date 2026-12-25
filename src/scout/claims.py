"""Reads issue comments for signs that an issue is taken, not open for work or not a real bug.

Phrasing varies, so these are heuristics. They lean toward saying "taken": skipping a free issue
costs little, while duplicating someone's work wastes their time and yours.
"""

import re

_DO = r"(?:work|tak|tackl|pick|fix|implement|submit|open|send|creat|contribut|investigat|start)"
# Clear offers only right after "I'd like to", unlike the words above.
_OFFER = (
    r"(?:help|build|extract|split|refactor|volunteer|handle|address|own|trace|move|migrate|port|write"
    r"|try|finish|propose|give (?:this|it))\b"
)
# Up to three words such as "would really", but never a negation: "I am not working on this".
_WORDS = r"(?: (?!not\b|no\b|never\b)[\w']+){0,3}"
_PR = r"(?:#\d+|\bprs?\b|\bpull requests?\b|/pull/\d+)"
_OPENED = (
    r"(?:\bi(?:'ve| have)?(?: (?!not\b|never\b)[\w']+)? |^)"
    r"(?:opened|submitted|raised|created|sent|put up)\b"
)

# Someone in the thread already has a working change.
_HAS_PATCH = r"\b(?:with|applied|tried|tested) your (?:patch|diff|fix|branch|change)\b"

_CLAIM = re.compile(
    rf"\b(?:i|we|team)(?:'d| would){_WORDS} (?:like|love) to {_OFFER}"
    rf"|\b(?:i|we)(?:'m| am|'re| are) proposing to\b"
    r"|\b(?:is|are) (?:this|it|the)(?: \w+)? (?:still |currently )?"
    r"(?:available|unassigned|unclaimed)\b"
    r"|\bscope (?:is )?(?:still |currently )?available\b"
    rf"|\b(?:i|we|team)(?:'d| would){_WORDS} (?:like|love|happy|glad) to\b"
    rf"(?! (?:ask|know|hear)).{{0,30}}\b{_DO}"
    rf"|(?:^|[,.!] ?)(?:would )?(?:love|happy|glad) to {_DO}"
    rf"|\bi(?:'m| am){_WORDS} (?:happy|glad|willing|going) to\b.{{0,20}}\b{_DO}"
    rf"|\bi(?:'m| am|'ve been| have been){_WORDS} (?:working on|picking|taking|tackling"
    r"|implementing|fixing|looking into (?:this|it)|on it\b)"
    rf"|(?:\bi(?:'m| am|'d be| would be){_WORDS} |^)interested (?:in|to)"
    rf" (?:{_DO}\w*|helping|this (?:issue|one|task))"
    rf"|\bi(?:'ll| will| can| want to| plan to){_WORDS} (?:take (?!a look)|work on|pick|submit"
    r"|open|send|fix|implement|create|attempt|tackle|look into (?:this|it))\b"
    r"|\b(?:can|could|may) i (?:please )?(?:take|work on|pick|(?:be|get) assigned)"
    r"|\bpossible for me to (?:take|work|pick)"
    r"|\bi(?:'ve| have)?(?: actually| already){0,2} put together (?:a |the )?(?:fix|pr|patch)\b"
    r"|\bassign\w* (?:this |it |the )?(?:issue |task )?to me\b|\bassign me\b|^/(?:assign|take)\b"
    r"|(?:^|[.!] )(?:taking|picking|claiming) (?:this|it)\b"
    r"|(?<!anyone )(?<!anybody )(?<!nobody is )(?<!not )\bworking on (?:a |the )?(?:fix|pr|patch)\b"
    rf"|{_OPENED}.{{0,60}}{_PR}"
    rf"|{_HAS_PATCH}"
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
_DOUBT = re.compile(
    r"(?<!you )\b(?:cannot|can't|could not|couldn't|unable to|not able to|not been able to"
    r"|haven't been able to|failed to|did not|didn't|does not|doesn't|no longer)"
    r"(?: \w+){0,2} reproduc"
    r"|(?<!you )\b(?:could not|couldn't|cannot|can't|unable to) (?:get|trigger|see|observe)"
    r" (?:the|this|that) (?:hang|bug|issue|error|crash|problem|failure|behaviou?r)\b"
    r"|\b(?:can|could|should) (?:this |the |issue |now |probably ){0,3}be closed\b"
    r"|\b(?:a )?duplicate of (?:#\d|https)"
    r"|\bfix (?:for this )?(?:is|landed|shipped|was released) in\b"
    r"|\b(?:includes|contains) the\b.{0,40}\bfix\b"
    r"|\b(?:already|now|since) (?:been )?(?:fixed|resolved)\b"
    r"|\b(?:looks?|seems?|appears?)(?: (?!not\b)\w+){0,3} (?:fixed|resolved)\b"
    r"|\b(?:has|have) been (?:fixed|resolved)\b"
    r"|(?:\b(?:is|was|are|were|looks) |^)fixed (?:in|on|by|via)"
    r" (?:#\d|https|`|v?\d|main\b|master\b)"
    r"|\bnot a (?:real )?bug\b|\bworking as (?:intended|designed)\b"
    r"|\b(?:this is|it's|it is) (?:the )?(?:intended|expected) behaviou?r\b"
    r"|\b(?:haven't found|found no) evidence that\b",
    re.IGNORECASE | re.MULTILINE,
)
_CONFIRM = re.compile(
    r"\b(?:i|we)(?: can| could|'ve| have)?(?: (?:also|still|just|easily|independently))?"
    r" reproduced?\b"
    r"|(?<!not )\b(?:was|were|am|'ve been|have been) able to reproduce\b"
    r"|(?:^|[.!] )(?:reproduced|confirmed)\b"
    r"|\breproduced (?:this|it) (?:in|on|with|locally|indep)"
    r"|\bstill (?:reproduc|happen|occur|present|broken|seeing|an issue|fail|hitting)"
    r"|\b(?:hit|hitting|having|seeing|facing) (?:this|the same|it)"
    r" (?:too|as well|issue|problem|bug)\b",
    re.IGNORECASE | re.MULTILINE,
)


def is_claim(text: str) -> bool:
    """Whether a comment sounds like someone taking the issue or already working on it."""
    return _CLAIM.search(_own_words(text)) is not None


def is_hold(text: str) -> bool:
    """Whether a comment says the issue is not open for outside work right now."""
    return _HOLD.search(_own_words(text)) is not None


def is_doubt(text: str) -> bool:
    """Whether a comment suggests the bug is fixed, intended or cannot be reproduced."""
    return _DOUBT.search(_own_words(text)) is not None


def is_confirmation(text: str) -> bool:
    """Whether a comment says the problem is real. One comment can both confirm and doubt."""
    return _CONFIRM.search(_own_words(text)) is not None


def opened_prs(text: str) -> set[int]:
    """Numbers the commenter says they opened. Some may be issues, so check them against PRs."""
    lines = _OPENED_LINE.findall(_own_words(text))
    return {int(number) for line in lines for number in _NUMBER.findall(line)}


def _own_words(text: str) -> str:
    # Quoted lines repeat other people's words.
    lines = (line.strip() for line in text.splitlines() if not line.startswith(">"))
    return "\n".join(lines).replace("\N{RIGHT SINGLE QUOTATION MARK}", "'")
