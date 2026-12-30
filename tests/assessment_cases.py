"""Fictional inputs and raw provider replies shared by offline assessment tests."""

COMPANY = r"""{
  "company": "Juniper Testworks (fictional)",
  "domain": "juniper-testworks.example",
  "evidence": [
    {"id":"E01","source_group":"vendor","method":"playwright","passage":"Our internal sandbox records every UI action, expected screen and actual screen under one synthetic session ID."},
    {"id":"E02","source_group":"independent-lab","method":"http","passage":"We replayed the vendor's synthetic sessions and verified action histories against the expected screens for each ID."},
    {"id":"E03","source_group":"vendor","method":"http","passage":"Support engineers tag incoming tickets with a failure category and a suggested resolution. Our documentation does not specify how long we retain them."},
    {"id":"E04","source_group":"vendor","method":"http","passage":"We store customer production videos for customer debugging only. Our standard agreement excludes third-party training use of these videos."},
    {"id":"E05","source_group":"vendor","method":"http","passage":"Our internal sandbox records every UI action, expected screen and actual screen under one synthetic session ID."}
  ]
}
"""

MIXED = r"""{
  "opportunities": [
    {
      "dataset": "Customer production videos",
      "workflow": "Debug a production session",
      "ai_task": "Evaluate visual error detection",
      "fit": "DEPRIORITIZE",
      "confidence": "MEDIUM",
      "confidence_reason": "The restriction is direct and comes from one published source.",
      "facts": [
        {"claim":"The standard agreement excludes third-party training use of customer production videos.","evidence_ids":["E04"]}
      ],
      "rationale": "A proposal to train on these existing videos conflicts with the stated use restriction.",
      "limitation": "The passage covers the standard agreement only.",
      "follow_up": "Do you have a separate opt-in collection of videos authorized for external training?"
    },
    {
      "dataset": "Synthetic action and screen histories",
      "workflow": "Replay synthetic UI sessions",
      "ai_task": "Score whether a browser agent reaches each expected screen",
      "fit": "PRIORITIZE",
      "confidence": "HIGH",
      "confidence_reason": "The sandbox documentation and independent replay observation agree about linked actions and screens.",
      "facts": [
        {"claim":"The internal sandbox records actions and expected and actual screens by session ID.","evidence_ids":["E01"]},
        {"claim":"An outside lab replayed the synthetic sessions against expected screens.","evidence_ids":["E02"]}
      ],
      "rationale": "Linked actions and expected states could support reproducible browser-agent evaluations.",
      "limitation": "Permission for external evaluation has not been established.",
      "follow_up": "Could your team license a set of synthetic sessions with expected screens for external evaluation?"
    },
    {
      "dataset": "Tagged support tickets",
      "workflow": "Triage support incidents",
      "ai_task": "Predict a failure category from an incoming request",
      "fit": "INVESTIGATE",
      "confidence": "MEDIUM",
      "confidence_reason": "One direct passage supports the tagging process.",
      "facts": [
        {"claim":"Support engineers tag tickets with failure categories and suggested resolutions.","evidence_ids":["E03"]}
      ],
      "rationale": "The categories may be useful labels if historical tickets are retained.",
      "limitation": "Retention and final resolution outcomes are unknown.",
      "follow_up": "Are historical ticket categories retained alongside the final verified resolution?"
    }
  ],
  "abstention": null
}
"""

ABSTENTION = r"""{
  "opportunities": [],
  "abstention": {
    "reason": "The showroom records no demonstrations and the practice sessions leave no logs or written evaluations.",
    "evidence_ids": ["E11", "E12"],
    "follow_up": "Which recurring workflow produces records that link an action to its outcome?"
  }
}
"""

ABSTENTION_PASSAGES = (
    "At our showroom visitors test the devices in person. We record no demonstrations.",
    "Trainers give oral feedback after practice. The sessions produce no logs or written evaluations.",
)
