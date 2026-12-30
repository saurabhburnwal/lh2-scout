"""Documented evidence coverage. No model scores, inferred permissions or fit changes."""

import re
from dataclasses import dataclass


def _pattern(expr: str) -> re.Pattern:
    return re.compile(r"\b(?:" + expr + r")\b", re.IGNORECASE)


# Keep reuse restrictions separate from generic retention or eligibility limits.
RESTRICTED_USE = _pattern(
    r"for the sole purpose of (?:providing|delivering|performing|operating)|"
    r"(?:solely|only) (?:to provide|for (?:customer|internal|service|debugging|support))|"
    r"(?:customer debugging|internal use|internal (?:model |AI )?training|service delivery) only|"
    r"(?:no (?:rights?|permission) to|(?:may |shall |will |do |does |are |is )?not|cannot|never)"
    r" (?:be )?(?:licen[cs]e[ds]?|relicen[cs]e[ds]?|redistributed?|resold|sold|sell|"
    r"share[ds]? (?:with (?:any )?third parties|externally)|train(?:ed)? on|"
    r"use[ds]? .{0,90}(?:train(?:ing)?|fine-tun\w*|commercial purposes|resale))|"
    r"(?:prohibit\w*|forbid\w*|exclude[sd]?|disallow\w*) .{0,55}"
    r"(?:training|external use|third.party use|resale|redistribution|licensing)|"
    r"(?:training|external use|resale|licensing|redistribution) (?:is )?"
    r"(?:forbidden|prohibited|not permitted|not allowed|restricted)"
)
RESTRICTED_ACCESS = _pattern(
    r"(?:cannot|never|do not|not permitted to) (?:be )?(?:export|download)\w*"
)
_AMBIGUOUS = _pattern(
    r"no|not|never|cannot|can't|without|unknown|unclear|unspecified|unconfirmed|"
    r"may|might|could|would|hypothetical|potentially|if|whether|subject to|"
    r"denied|restricted|prohibit\w*|exclude[sd]?|disallow\w*|forbid\w*"
)
# A software subscription or the right to *receive* records does not demonstrate
# a route to external reuse. Require a specific use or an external recipient.
_COMMERCIAL = _pattern(
    r"(?:we licen[cs]e|licen[cs]es|licensed|licensing agreement|"
    r"granted (?:a |an )?(?:commercial )?licen[cs]e|permits?)"
    r" (?!software\b)(?!.{0,70}\bfrom\b).{0,90}?"
    r"(?:to (?:third.parties|partners|researchers)|(?:external|third.party|commercial) "
    r"(?:(?:AI|model|machine learning) )?(?:use|reuse|training|evaluation)|"
    r"for (?:AI|model|machine learning) (?:training|evaluation))"
)
_VOLUME = (
    r"(?:contains?|includes?|holds?|recorded|collected|amassed|processed|stored|"
    r"archive of|dataset of|corpus of) (?:over |more than |about |nearly )?"
    r"\d[\d,.]*(?: ?(?:k|m|bn|thousand|million|billion|trillion))?\+? "
    r"(?:(?:distinct|unique|verified|annotated|labelled|labeled|de-identified|historical|"
    r"training|tagged|support|patient|clinical|customer|production|public|private) ){0,3}"
    r"(?:records|examples|samples|images|clips|hours of (?:speech|audio|video)|"
    r"documents|transactions|logs|sessions|recordings|events|tickets|issues|"
    r"calls|messages|reports|traces|actions|cases|invoices|videos|runs)"
)


@dataclass(frozen=True)
class Factor:
    key: str
    label: str
    weight: int
    unknown: str
    # The strongest applicable rule wins. Every rule carries its own explanation.
    rules: tuple[tuple[str, re.Pattern, str], ...]


FACTORS = (
    Factor(
        "rights",
        "Ownership & licensing",
        25,
        "Who can authorize external reuse?",
        (
            ("restricted", RESTRICTED_USE, "A stated use limit needs review before outreach."),
            (
                "supported",
                _COMMERCIAL,
                "A licensing arrangement or specific use is documented. Check the permitted scope.",
            ),
            (
                "partial",
                _pattern(
                    r"owns|customers own|ownership|retains? (?:all )?rights|consent|opt.in|licensing"
                ),
                "Control or consent is mentioned. External reuse still needs confirmation.",
            ),
        ),
    ),
    Factor(
        "proprietary",
        "Proprietary records",
        20,
        "Are the records unique to this source?",
        (
            (
                "supported",
                _pattern(r"proprietary|first.party|exclusive (?:collection|archive|dataset)"),
                "The source describes first-party or proprietary material.",
            ),
            (
                "partial",
                _pattern(r"internal|private|in.house|non.public|customer.generated"),
                "The source describes a private context. Exclusivity is unclear.",
            ),
        ),
    ),
    Factor(
        "utility",
        "AI task relevance",
        15,
        "Which inputs can be matched to outcomes?",
        (
            (
                "supported",
                _pattern(
                    r"expected .{0,40}actual|(?:against|with) (?:the )?expected (?:screens?|results?)|"
                    r"(?:link\w*|match\w*|pair\w*) .{0,60}(?:outcomes?|resolution|results?|labels?)|"
                    r"(?:model|machine learning|AI) (?:training|evaluation)"
                ),
                "The source describes paired results or a specific model use.",
            ),
            (
                "partial",
                _pattern(
                    r"outcomes?|resolutions?|feedback|labels?|categories|ratings?|scores?|status"
                ),
                "A possible target is documented. Check its link to the original input.",
            ),
            (
                "partial",
                _pattern(
                    r"(?:records?|recorded|logs?|logged|tracks?|tracked) "
                    r"(?:each|every) .{0,36}\brun\b.{0,70}(?:each|every) step"
                ),
                "The source records individual steps. Check whether final outcomes are linked.",
            ),
        ),
    ),
    Factor(
        "scale",
        "Data scale",
        10,
        "How many usable records are available?",
        (
            (
                "supported",
                _pattern(_VOLUME),
                "The source quantifies records. Check the share available for this task.",
            ),
        ),
    ),
    Factor(
        "quality",
        "Data quality",
        10,
        "How are annotations or outcomes verified?",
        (
            (
                "supported",
                _pattern(
                    r"verified|human.reviewed|expert.reviewed|double.checked|audited|ground truth"
                ),
                "The source describes verification or review.",
            ),
            (
                "partial",
                _pattern(r"tag(?:s|ged|ging)?|label(?:s|led|ed)?|annotat(?:ed|ions?)|categories"),
                "Tags or annotations are documented. Their accuracy is unknown.",
            ),
        ),
    ),
    Factor(
        "access",
        "Accessibility",
        10,
        "Is there a documented way to retrieve records?",
        (
            (
                "restricted",
                RESTRICTED_ACCESS,
                "The source limits retrieval. Check for an authorized alternative.",
            ),
            (
                "supported",
                _pattern(r"exports?|download(?:ed|s|able)?|exporting|exported"),
                "A retrieval method is documented. Access may depend on account permissions.",
            ),
            (
                "partial",
                _pattern(r"API|webhooks?|CSV|JSON|schema"),
                "A format or interface is mentioned. Check field-level access.",
            ),
        ),
    ),
    Factor(
        "partnership",
        "Partnership readiness",
        10,
        "Is there a precedent for sharing these records?",
        (
            (
                "supported",
                _COMMERCIAL,
                "A licensing signal justifies asking about a comparable agreement.",
            ),
            (
                "partial",
                _pattern(r"data partnership|data sharing|research collaboration|licensing program"),
                "A collaboration is mentioned. Check eligibility for this use.",
            ),
        ),
    ),
)


def coverage(sentences: list[tuple[str, str]]) -> dict:
    """Use scoped citations only. An explicit restriction answers a question fully."""
    rows, blockers = [], []
    score = covered = 0
    clear = [(eid, s) for eid, s in sentences if not _AMBIGUOUS.search(s) and "?" not in s]
    for f in FACTORS:
        ids = []
        state, reason = "unknown", f.unknown
        for kind, pattern, explanation in f.rules:
            eligible = sentences if kind == "restricted" else clear
            ids = list(dict.fromkeys(eid for eid, s in eligible if pattern.search(s)))
            if ids:
                state, reason = kind, explanation
                covered += f.weight
                score += f.weight / 2 if kind == "partial" else f.weight
                if kind == "restricted":
                    blockers.append(reason)
                break
        rows.append(
            {
                "key": f.key,
                "label": f.label,
                "weight": f.weight,
                "state": state,
                "reason": reason,
                "evidence_ids": ids,
            }
        )
    return {"score": score, "covered_weight": covered, "factors": rows, "blockers": blockers}
