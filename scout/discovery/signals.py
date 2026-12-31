"""Retrieval signals only. A matched word never establishes rights or fit."""

import re
from collections import Counter
from urllib.parse import urlsplit

# A fixed vocabulary limits what untrusted prose can put into a follow-up search.
# Prefer a specific record over the generic words 'data', 'content' and 'records'.
_RECORD_TYPES = (
    r"session (?:replays?|recordings?)|audit logs?|run histor(?:y|ies)|"
    r"issue histor(?:y|ies)|support tickets?|user submissions?|"
    r"vault (?:contents?|data|secrets?)|medical records?|clinical notes?|test results?|test cases?|pull requests?|"
    r"questions and answers|questions?, answers?|Q&A|posts and comments|posts?|comments?|data API|"
    r"training datasets?|training data|source code|speech recordings?|"
    r"conversations?|articles?|web crawl|turn-taking|audio recordings?|"
    r"recordings?|sessions?|replays?|traces?|logs?|screenshots?|videos?|images?|"
    r"annotations?|captions?|transactions?|payments?|invoices?|labels?|tickets?|"
    r"issues?|bookings?|orders?|messages?|calls?|documents?|outcomes?|evaluations?|"
    r"datasets?|workflows?|events?|ratings?|commits?|transcripts?|claims?|"
    r"reviews?|demonstrations?|tasks?|requests?|reports?|leads?"
)
_SPECIFIC = re.compile(rf"\b(?:{_RECORD_TYPES})\b", re.IGNORECASE)
_RIGHT = re.compile(
    r"\b(?:rights?|ownership|owns?|licen[cs]\w*|sublicen[cs]\w*|relicen[cs]\w*|"
    r"consent|opt[- ]out|redistribut\w*|resell\w*|third[- ]party|"
    r"sole(?:ly| purpose)|permitted|authorized|prohibit\w*|restric\w*|"
    r"(?:may|will|shall|does|do|can) not (?:use|share|train|sell|transfer)|"
    r"(?:cannot|can[’']t) (?:use|share|train|sell|transfer|decrypt|access|read))\b",
    re.IGNORECASE,
)
_LIFETIME = re.compile(
    r"\b(?:retention|retain\w*|delet\w*|erased?|expir\w*|purge\w*|anonymi[sz]\w*)\b", re.IGNORECASE
)
_AI = re.compile(
    r"\b(?:training|train|fine[- ]?tun\w*|machine learning|AI (?:features?|models?)|"
    r"model (?:development|evaluation))\b",
    re.IGNORECASE,
)
_OUTCOME = re.compile(
    r"\b(?:outcomes?|resolutions?|completed|completion|resolved|failed|success(?:ful)?|"
    r"cancel+ed|triaged|cycle time|duration|expected|actual|failure|accuracy|"
    r"reviewed|annotated|corrected|labeled|labelled|verified)\b",
    re.IGNORECASE,
)
_SCHEMA = re.compile(
    r"\b(?:schema|columns?|fields?|CSV|JSON|timestamps?|properties|identifier|"
    r"history export|run ID|session ID|issue ID)\b",
    re.IGNORECASE,
)
_DEAL = re.compile(
    r"\b(?:licen[cs](?:e[ds]?|ing)|partnerships?|partnered|collaboration|"
    r"agreement|commercial|grants?|royalt\w*)\b",
    re.IGNORECASE,
)
_SCALE = re.compile(
    r"\b\d[\d,.]*\s*(?:k|m|b|millions?|thousands?|billions?|TB|GB|hours?|days?|months?|years?)\b",
    re.IGNORECASE,
)
_NEGATIVE = re.compile(
    r"\b(?:no|never|not|cannot|can[’']t|only|except|unless|solely|restrict\w*|"
    r"exclude\w*|prohibit\w*|forbid\w*|without|opt[- ]out)\b",
    re.IGNORECASE,
)


_CONTROL = re.compile(
    r"\b(?:sole purpose|solely (?:to (?:provide|perform|operate|deliver)|for)|retain\w* (?:all )?rights?|(?:customer|you) (?:will )?own|"
    r"(?:cannot|can[’']t) (?:decrypt|access|read)|not (?:use|share).{0,80}(?:train|model)|"
    r"cannot be used.{0,60}without.{0,35}approval)\b",
    re.IGNORECASE,
)
_AGREEMENT = re.compile(
    r"\b(?:partnerships? with|(?:licen[cs](?:e|ing)|data sharing) agreements?|"
    r"(?:signed|granted|secured|obtained) (?:an? )?licen[cs]|fully licensed|"
    r"agreed to (?:license|provide)|licen[cs]ed (?:to|from))",
    re.IGNORECASE,
)
_TERM = re.compile(r"\b(?:final|remaining|additional) \d+[- ](?:day|month|year)s?\b", re.IGNORECASE)
_OFFER = re.compile(
    r"\b(?:licen[cs]\w*|access to|provid\w+|includes?|contains?)\b.{0,100}"
    r"\b(?:datasets?|questions?, answers?|annotations?|training data|"
    r"turn-taking|images?|conversations?|public posts?|transcripts?)\b",
    re.IGNORECASE,
)
_CONFIG = re.compile(
    r"\b(?:configur\w*|customiz\w*|settings?|administrators?|admins?|owners?|"
    r"select|adjust|override|change)\b",
    re.IGNORECASE,
)
_DURATION_ROW = re.compile(r":\s*\d+\s*(?:days?|months?|hours?|years?)\b", re.IGNORECASE)


def duration_row(text: str, path: str) -> bool:
    # Require a scoped time value in retention documentation, never a pricing period.
    return bool(
        "retention" in urlsplit(path).path.lower()
        and _DURATION_ROW.search(text)
        and topics(text)
        and not re.search(r"\b(?:free|discount|offer|trial)\b", text, re.IGNORECASE)
    )


def topics(text: str) -> set[str]:
    return {word.lower() for word in _SPECIFIC.findall(text)}


def subject(passages: list[str]) -> str:
    """Pick a record from the strongest observation, in document order for ties."""
    counts = Counter(term for text in passages for term in topics(text))
    for text in passages:
        words = _SPECIFIC.findall(text.lower())
        if words:
            return max(words, key=lambda w: (" " in w, counts[w]))
    return "customer data"


def shared_records(left: str, right: str) -> bool:
    """A retrieval hint only. One generic topic such as 'sessions' is insufficient."""

    def words(value):
        return {
            word.removesuffix("s")
            for word in re.findall(r"[a-z]{4,}", value.lower())
            if word not in {"this", "that", "with", "from", "their", "data", "using", "each"}
        }

    a = {topic.removesuffix("s") for topic in topics(left)}
    b = {topic.removesuffix("s") for topic in topics(right)}
    return bool(a & b) and len(words(left) & words(right)) >= 3


def indicators(text: str) -> set[str]:
    tags = set()
    if _RIGHT.search(text) or _CONTROL.search(text):
        tags.add("rights")
    if _LIFETIME.search(text) or (_DURATION_ROW.search(text) and topics(text)):
        tags.add("retention")
    if _SCHEMA.search(text):
        tags.add("schema")
    if _OUTCOME.search(text):
        tags.add("outcome")
    if _SCALE.search(text):
        tags.add("scale")
    if _AI.search(text):
        tags.add("training")
    if _DEAL.search(text) and (
        "training" in tags
        or _TERM.search(text)
        or re.search(r"\b(?:data|datasets?|content|copyright|archive)\b", text, re.IGNORECASE)
    ):
        tags.add("commercial")
    return tags


def qualifies(text: str, tags: set[str]) -> bool:
    """Allow field lists, metric definitions and scoped clauses without an action verb."""
    if "commercial" in tags and re.search(r"\bdata partnership with [A-Z]", text):
        return True
    if (
        "commercial" in tags
        and _TERM.search(text)
        and re.search(r"\bagreement\b", text, re.IGNORECASE)
    ):
        return True
    if _OFFER.search(text) and re.search(
        r"\b(?:API|expert-vetted|training|annotated|hand-labeled|commercial)\b", text, re.IGNORECASE
    ):
        return True
    if {"commercial", "training"} <= tags and _AGREEMENT.search(text):
        return True
    return (
        bool(tags & {"schema", "outcome", "retention", "rights", "commercial"})
        and bool(topics(text))
        and (
            len(tags) >= 2
            or bool(
                re.search(
                    r"\b(?:means|from|between|contains|includes|fields|columns|retains?|"
                    r"decrypt|access|after|within|until|belong\w*|own\w*|license|rights?)\b",
                    text,
                    re.IGNORECASE,
                )
            )
        )
    )


def strength(text: str, tags: set[str], path: str) -> int:
    """Measure specificity for retrieval. A prohibition is valuable evidence too."""
    points = 2 * len(tags)
    if "scale" in tags and "outcome" in tags and topics(text):
        points += 5
    if _OFFER.search(text):
        points += 5
        if re.search(
            r"\b(?:API|expert-vetted|hand-labeled|annotated|training)\b", text, re.IGNORECASE
        ):
            points += 5
    if "commercial" in tags and _AGREEMENT.search(text):
        points += 11
    if "rights" in tags and _CONTROL.search(text):
        # Controlling an application is distinct from controlling customer material.
        points += 10
        if re.search(
            r"\b(?:submissions?|customer (?:content|data)|user content|personal data)\b",
            text,
            re.IGNORECASE,
        ):
            points += 6
    if "retention" in tags and "retention" in text.lower() and _CONFIG.search(text):
        points += 14
        if re.search(r"\b(?:configur\w*|customiz\w*|adjust|override)\b", text, re.IGNORECASE):
            points += 5
    if duration_row(text, path):
        points += 12
        if re.search(
            r"\b(?:enabled|disabled|unless|default|optional|opt.in)\b", text, re.IGNORECASE
        ):
            points += 6
    if re.search(
        r"\b(?:liable|liability|indemnif\w*|force majeure|disclaims?|warranties)\b",
        text,
        re.IGNORECASE,
    ):
        points -= 10
    if tags & {"commercial", "rights"}:
        points += 4
    if "retention" in tags and "scale" in tags:
        points += 5
    if tags & {"rights", "training", "retention"} and _NEGATIVE.search(text):
        points += 5
    if "outcome" in tags and ("schema" in tags or len(_OUTCOME.findall(text)) > 1):
        points += 5
    path = urlsplit(path).path.lower()
    if "rights" in tags and re.search(r"terms|dpa|legal|agreement|ownership", path):
        points += 5
    if "schema" in tags and re.search(r"api|schema|export|field", path):
        points += 5
    if "outcome" in tags and re.search(r"insights|analytics|histor|metrics|outcomes", path):
        points += 4
    if "training" in tags and re.search(r"ai[-/]|model|training", path):
        points += 4
    return points


def different_qualification(left: str, right: str) -> bool:
    """Never deduplicate away a changed number, polarity or condition."""

    def signature(text):
        return re.findall(r"\b\d+(?:[.,]\d+)*\b", text), _NEGATIVE.findall(text.casefold())

    return signature(left) != signature(right)
