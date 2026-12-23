"""English terms in Hebrew dictation. This module may edit a reviewable draft, never executable input."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from . import UserError

# Only isolated terms. Avoid ambiguous common Hebrew words like קוד, גיטרה, פרטי, או and גיל.
# An English word which was already recognized keeps its original spelling.
TERMS = {
    "subagent": "סאב אג'נט|סאב אייג'נט|סאב אייגנט|סאב אגנט|סאבג'נט|סאבאג'נט|סאבאייג'נט|סאבייג'נט|סב אג'נט|סב אייג'נט|סבג'נט|סאב איג'נט|sub agent",
    "subagents": "סאב אג'נטים|סאב אייג'נטים|סאבאיג'נטים|סאבאג'נטים|סאבייג'נטס|sub agents",
    "agent": "אייג'נט|אג'נט|איג'נט",
    "agents": "אייג'נטים|אג'נטים|אייג'נטס",
    "grilling": "גרילינג|גרילין",
    "Claude Code": "קלוד קוד|קלאוד קוד",
    "Claude": "קלוד",
    "OpenCode": "אופן קוד|אופנקוד|אופן קודד",
    "VS Code": "וי אס קוד|ויזואל סטודיו קוד",
    "Chrome": "כרום|גוגל כרום",
    "PowerPoint": "פאוור פוינט|פאואר פוינט|פאוורפוינט",
    "Word": "וורד",
    "Excel": "אקסל",
    "Outlook": "אאוטלוק|אאוט לוק",
    "Teams": "טימס|טימז",
    "GitHub": "גיטהאב|גיט האב|גיטהב",
    "GitLab": "גיטלאב|גיט לאב",
    "Git": "גיט",
    "Jira": "ג'ירה",
    "Slack": "סלאק",
    "code review": "קוד ריוויו|קוד ריביו|קוד רוויו|קוד ריוויאו",
    "review": "ריוויו|ריביו",
    "PR": "פי אר|פי ארא",
    "pull request": "פול ריקווסט|פול ריקוסט|פול ריקווסטים|פול רקווסט",
    "commit": "קומיט|קמיט",
    "branch": "בראנץ'|בראנץ|ברנץ'",
    "merge": "מרג'|מרג'י|מרג׳",
    "build": "בילד",
    "debug": "דיבאג|דיבג",
    "bug": "באג",
    "fix": "פיקס",
    "diff": "דיף",
    "refactor": "ריפקטור|ריפקטר|ריפאקטור|ריפקטורינג",
    "unit test": "יוניט טסט|יוני טסט",
    "unit tests": "יוניט טסטס|יוניט טסטים|יוני טסטס|יוניטסטים",
    "test suite": "טסט סוויט|טסט סויט",
    "backend": "בקאנד|בקנד|בק אנד|באק אנד|באקאנד",
    "frontend": "פרונטאנד|פרונט אנד|פרונטנד",
    "migration": "מיגריישן|מיגרציה|מייגריישן",
    "API": "איי פי איי|איי פי אי|אי פי איי|איי פיאיי|איי פי איי",
    "SDK": "אס די קיי",
    "UI": "יו איי",
    "UX": "יו איקס",
    "LLM": "אל אל אם",
    "AI": "איי איי|איי אי",
    "SQL": "אס קיו אל",
    "JSON": "ג'ייסון|ג'יסון",
    "Python": "פייתון|פייטון",
    "Docker": "דוקר",
    "Kubernetes": "קוברנטיס|קוברנטס",
    "database": "דאטה בייס|דאטאבייס|דטה בייס",
    "cache": "קאש",
    "server": "סרבר",
    "prompt": "פרומפט",
    "token": "טוקן",
    "tokens": "טוקנים",
    "pipeline": "פייפליין|פייפ ליין",
    "CI": "סי איי",
    "CI/CD": "סי איי סי די",
    "logs": "לוגים|לוגס",
    "deploy": "דיפלוי",
    "deployment": "דיפלוימנט",
    "rollback": "רולבק|רול בק",
    "release": "ריליס|ריליז",
    "version": "ורסיה",
    "staging": "סטייג'ינג",
    "production": "פרודקשן|פרודקשיין",
    "sandbox": "סנדבוקס|סנד בוקס",
    "endpoint": "אנדפוינט|אנד פוינט",
    "sprint": "ספרינט",
    "ticket": "טיקט",
    "roadmap": "רודמפ|רודמאפ|רוד מאפ|רוד מפ",
    "deadline": "דדליין|דד ליין",
    "meeting": "מיטינג",
    "feedback": "פידבק|פיד בק",
    "status": "סטטוס|סטאטוס|סטייטס",
    "dashboard": "דשבורד|דאשבורד|דש בורד",
    "presentation": "פרזנטציה",
    "draft": "דראפט|דרפט",
    "action item": "אקשן אייטם|אקשן אייטם",
    "action items": "אקשן אייטמס|אקשן אייטמים|אקשן אייטמז",
    "follow-up": "פולואפ|פולו אפ",
    "update": "אפדייט",
    "OKR": "או קיי אר",
    "KPI": "קיי פי איי",
    "report": "ריפורט",
    "budget": "באדג'ט",
    "milestone": "מיילסטון|מייל סטון",
    "brief": "בריף",
    "summary": "סאמרי",
    "plan": "פלאן",
}

# The optional address-independent glossary is deliberately plain text.
# It cannot supply keyboard shortcuts, addresses, shell commands or code.
PREFIXES = ("", "וה", "ל", "ה", "ו", "ב", "מ", "ש", "כ", "לה", "מה", "בה", "של", "ול", "וב")
WORD = re.compile(r"[a-zA-Z0-9א-ת]+(?:['׳’][a-zA-Z0-9א-ת]*)*")
MARKS = str.maketrans({"׳": "'", "’": "'", "־": "-"})


def read_terms():
    from .settings import file_name

    path = file_name().with_name("terms.txt")
    try:
        if not path.exists():
            return ()
        if path.stat().st_size > 65536:
            raise ValueError
        return parse_terms(path.read_text(encoding="utf-8-sig"))
    except (ValueError, UnicodeError, OSError):
        raise UserError(
            "Check terms.txt in your Windows profile. Use one Hebrew spelling = English term per line."
        ) from None


def parse_terms(raw):
    pairs = []
    for row in raw.splitlines():
        if not row.strip() or row.strip().startswith("#"):
            continue
        left, sep, right = row.strip().partition("=")
        a, b = left.strip(), right.strip()
        if (
            not sep
            or not re.fullmatch(r"[א-ת][א-ת׳’' -]{0,56}", a)
            or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9. _+#/-]{0,39}", b)
            or len(a.split()) > 5
            or len(pairs) >= 300
        ):
            raise ValueError("Invalid vocabulary")
        pairs.append((a, b))
    return tuple(pairs)


def tokens(s):
    return tuple(m.group().casefold() for m in WORD.finditer(s.translate(MARKS)))


@lru_cache(3)
def glossary(custom=()):
    d = {tokens(v): name for name, items in TERMS.items() for v in items.split("|")}
    d.update({tokens(a): b for a, b in custom})
    return d


def render(text, custom=(), *, spoken=False):
    """Rewrite only recognized whole terms. Never feed the result to a command parser."""
    if not re.search("[א-ת]", text):
        return text
    text = unicodedata.normalize("NFC", text)
    d = glossary(custom)
    spans = list(WORD.finditer(text.translate(MARKS)))
    i = start = 0
    out = []
    while i < len(spans):
        m = spans[i]
        key = []
        match = None
        for j in range(i, min(i + 5, len(spans))):
            if j > i and not re.fullmatch(r"[\s\-־]+", text[spans[j - 1].end() : spans[j].start()]):
                break
            key.append(spans[j].group().casefold())
            for prefix in PREFIXES:
                if not key[0].startswith(prefix) or not (part := key[0][len(prefix) :]):
                    continue
                if val := d.get((part, *key[1:])):
                    if (
                        val in ("build", "cache")
                        and not prefix.endswith("ה")
                        and (part,) not in {tokens(a) for a, b in custom}
                    ):
                        # בילד can mean “in a child”, קאש also means cash.
                        context = r"\b(?:[a-z]{2,}|קוד|ה?קומפילציה|ה?שרת|ה?גרסה|ה?פייפליין|ה?פרויקט|ה?מרג['׳]?|ה?דיפלוי|ה?פיתוח|ה?קומיט|ה?בדיקות)\b"
                        if not re.search(context, text, re.I):
                            continue
                    match = (j, prefix, val)
                    break
        if not match:
            i += 1
            continue
        j, prefix, val = match
        before = text[start : m.start()]
        end = spans[j].end()
        if spoken:
            # Bilingual speech models often surround a borrowed word with false punctuation.
            before = re.sub(r"[.,]+ +$", " ", before)
            if end < len(text) and text[end : end + 2] == ", ":
                end += 1
        out += [before, prefix + "-" if prefix else "", val]
        start = end
        i = j + 1
    out.append(text[start:])
    s = "".join(out)
    # Keep the punctuation in code-switched text supplied by the speaker.
    return s.rstrip().removesuffix(".") if spoken and not re.search("[a-zA-Z]", text) else s
