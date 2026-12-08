"""Small text helpers shared by the assistant, the evaluation harness and the HR analytics pages."""

import re

TOPICS = ["Leave", "Insurance", "Expenses", "Remote Work", "Onboarding", "Conduct", "Pay & Contracts", "General"]

# First match wins. Matched against a policy section title (then the document name) for answered
# questions, or against the question itself when nothing in the policies answered it.
_TOPIC_RULES = [
    ("Leave", r"leave|sabbatical|bereavement|holiday|vacation|time off"),
    ("Insurance", r"insurance|coverage|hospital|enrol|exclusion|medical|dependent|e-card"),
    ("Expenses", r"expense|reimburs|travel|hotel|meal|receipt|gym"),
    ("Remote Work", r"remote|hybrid|working hours|work from|abroad|another country"),
    ("Onboarding", r"onboard|joiner|first week|laptop|induction"),
    ("Conduct", r"conduct|behaviour|harass|ethic|discriminat"),
    ("Pay & Contracts", r"salary|payslip|payroll|bonus|stock|vesting|notice period|resign|increment|contract"),
]

# Phrases that show the assistant declined instead of inventing an answer.
DECLINE_PHRASES = (
    "couldn't find",
    "could not find",
    "can't find",
    "cannot find",
    "unable to find",
    "didn't find",
    "did not find",
    "not find",
    "no information",
    "not mentioned",
    "not covered in",
    "doesn't cover",
    "does not cover",
    "don't cover",
    "do not cover",
    "not specified",
    "not addressed",
    "don't have",
    "do not have",
    "not in the policy",
    "not included in",
    "hr inquiry",
    "log an inquiry",
    "raise this with hr",
)


def topic_for(*texts: str) -> str:
    """Classify into one of TOPICS by checking each text in turn (most specific first)."""
    for text in texts:
        low = (text or "").lower().replace("_", " ")
        for topic, pattern in _TOPIC_RULES:
            if re.search(pattern, low):
                return topic
    return "General"


def looks_declined(answer: str) -> bool:
    """True when the answer says the policies don't cover the question (a knowledge gap)."""
    low = answer.lower().replace("’", "'")
    return any(p in low for p in DECLINE_PHRASES)
