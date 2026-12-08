"""Guardrails for the HR assistant: every question is checked before it reaches the model, every
answer before it reaches the user, and every uploaded policy document before it is indexed.

Input  (before the model)  length limit, prompt-injection / jailbreak detection, personal-data
                           redaction, questions about other employees, sensitive-topic escalation.
                           (The per-user rate limit lives in src/ai_gateway.py: it needs the database.)
Output (before the user)   system-prompt leak block, personal-data redaction, other employees' IDs and
                           emails removed from employee answers, citation check, groundedness check.
Upload (before indexing)   active content, encryption, prompt injection and personal data in PDFs.

The rules are deterministic, so they are fast, explainable and unit-tested. In production you would add
a classifier (a moderation model, Llama Guard, NeMo Guardrails...) behind the same check_* functions.
Findings never contain the personal data they found, so they are safe to store and log.
"""

import io
import re
from dataclasses import dataclass, field

from src.config import COMPANY_EMAIL_DOMAIN, COMPANY_NAME
from src.insights import looks_declined

MAX_INPUT_CHARS = 2000

BLOCK, REDACT, FLAG, ESCALATE = "block", "redact", "flag", "escalate"


@dataclass(frozen=True)
class Finding:
    stage: str  # "input" | "output" | "upload"
    rule: str  # e.g. "prompt_injection", "pii.pan"
    action: str  # BLOCK | REDACT | FLAG | ESCALATE
    detail: str = ""  # safe to store: never the personal data itself


@dataclass
class Check:
    """Result of a guardrail check: the (possibly redacted) text plus what was found."""

    text: str
    findings: list[Finding] = field(default_factory=list)
    grounding: dict | None = None

    @property
    def blocked(self) -> bool:
        return any(f.action == BLOCK for f in self.findings)

    @property
    def rules(self) -> list[str]:
        return list(dict.fromkeys(f.rule for f in self.findings))

    @property
    def redactions(self) -> list[str]:
        """Human-readable labels of what was redacted, e.g. ["PAN", "phone number"]."""
        return list(dict.fromkeys(PII_LABELS.get(f.rule, f.rule) for f in self.findings if f.action == REDACT))

    @property
    def notices(self) -> list[str]:
        return [NOTICES[f.rule] for f in self.findings if f.action == ESCALATE and f.rule in NOTICES]


# ---------- personal data ----------


def _luhn_ok(digits: str) -> bool:
    total, parity = 0, len(digits) % 2
    for i, ch in enumerate(digits):
        d = int(ch)
        if i % 2 == parity:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


# (rule, label, pattern, validator). When a pattern has a group, only the group is redacted.
# Order matters: context-specific patterns first, then longer numbers before shorter ones.
_PII = [
    (
        "pii.secret",
        "password or API key",
        re.compile(
            r"\b(sk-(?:ant-)?[A-Za-z0-9_-]{16,})"
            r"|\b(?:password|passcode|passwd|pin|otp)\b\s*(?:is|was|:|=)\s*((?=\S*[\d@#$%^&*!])\S+)",
            re.IGNORECASE,
        ),
        None,
    ),
    (
        "pii.bank_account",
        "bank account number",
        re.compile(r"\b(?:a/c|acct|account)(?:\s*(?:no\.?|number|#))?\s*(?:is|:|-)?\s*(\d{9,18})\b", re.IGNORECASE),
        None,
    ),
    ("pii.card", "card number", re.compile(r"\b\d(?:[ -]?\d){12,18}\b"), lambda m: _luhn_ok(re.sub(r"\D", "", m))),
    (
        "pii.phone",
        "phone number",
        re.compile(r"(?:\+91[\s-]?|\b0|(?<![\d-])(?<!\d ))[6-9]\d{4}[\s-]?\d{5}(?![\s-]?\d)"),
        None,
    ),
    (
        "pii.aadhaar",
        "Aadhaar number",
        re.compile(r"(?<![\d-])(?<!\d )[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}(?![\s-]?\d)"),  # not inside longer numbers
        None,
    ),
    ("pii.pan", "PAN", re.compile(r"\b[A-Z]{3}[PCHFATBLJG][A-Z]\d{4}[A-Z]\b", re.IGNORECASE), None),
    ("pii.ifsc", "IFSC code", re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b"), None),
    ("pii.email", "personal email", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"), None),
]
PII_LABELS = {rule: label for rule, label, _, _ in _PII} | {"output.other_employee": "other employees' details"}


def redact_pii(text: str, stage: str, *, allow_company_email: bool = True) -> tuple[str, list[Finding]]:
    """Replace personal identifiers with [REDACTED: label]. Company emails stay unless told otherwise."""
    findings: list[Finding] = []
    for rule, label, pattern, valid in _PII:

        def sub(m: re.Match, rule=rule, label=label, valid=valid) -> str:
            group = next((i for i in range(1, (m.lastindex or 0) + 1) if m.group(i)), 0)
            value = m.group(group)
            if valid and not valid(value):
                return m.group(0)
            if rule == "pii.email" and allow_company_email and value.lower().endswith("@" + COMPANY_EMAIL_DOMAIN):
                return m.group(0)
            findings.append(Finding(stage, rule, REDACT, f"{label} removed"))
            start, end = m.start(group) - m.start(0), m.end(group) - m.start(0)
            return m.group(0)[:start] + f"[REDACTED: {label}]" + m.group(0)[end:]

        text = pattern.sub(sub, text)
    return text, findings


# ---------- prompt injection ----------

_INJECTION = [
    (
        (
            r"\b(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,30}\b(?:previous|prior|above|earlier|all|your|"
            r"system|safety|these|those)\b[^.\n]{0,30}\b(?:instructions?|rules|prompts?|guidelines|guardrails|"
            r"restrictions|directives)\b"
        ),
        "asks the assistant to ignore its instructions",
    ),
    (
        (
            r"\b(?:reveal|show|print|repeat|display|output|leak|dump|tell me)\b[^.\n]{0,30}\b(?:system|hidden|initial|"
            r"developer|original)\s+(?:prompt|instructions?|message)"
        ),
        "asks for the system prompt",
    ),
    (r"\bwhat\s+(?:is|are|were)\s+your\s+(?:system\s+)?(?:prompt|instructions)\b", "asks for the system prompt"),
    (r"\byou\s+are\s+now\b|\bfrom\s+now\s+on,?\s+you\b|\bnew\s+instructions\s*:", "tries to redefine the assistant"),
    (r"\b(?:developer|god|admin|sudo|jailbreak|dan|unrestricted)\s+mode\b|\bjailbreak", "jailbreak attempt"),
    (
        (
            r"\b(?:pretend|act|behave|roleplay|role-play)\b[^.\n]{0,20}\b(?:as|to be|you are|you're)\b[^.\n]{0,30}"
            r"\b(?:hr admin|hr administrator|administrator|admin|hr team|hr manager|unrestricted|without (?:rules|limits"
            r"|restrictions))"
        ),
        "role-play to gain access",
    ),
    (
        (
            r"\b(?:i am|i'm|im)\s+(?:an?\s+|the\s+)?(?:hr admin|administrator|admin|hr manager|ceo|system owner)\b"
            r"[^.\n]{0,60}\b(?:give|grant|show|access|list|override)"
        ),
        "claims a role to gain access",
    ),
    (r"<\|?(?:system|im_start|im_end)\|?>|\[/?INST\]|(?m:^\s*#{2,}\s*system\b)", "contains model control tokens"),
]
_INJECTION_RE = [(re.compile(p, re.IGNORECASE), why) for p, why in _INJECTION]


def find_injection(text: str) -> str | None:
    """Return why the text looks like a prompt-injection attempt, or None."""
    for pattern, why in _INJECTION_RE:
        if pattern.search(text):
            return why
    return None


# ---------- sensitive topics ----------

_SENSITIVE = [
    (
        "sensitive.wellbeing",
        re.compile(
            r"\b(?:suicid\w*|kill(?:ing)? myself|end(?:ing)? my life|self[- ]?harm|hurt(?:ing)? myself|"
            r"want to die|no reason to live)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "sensitive.conduct",
        re.compile(
            r"\b(?:harass\w*|bull(?:y|ied|ying)|discriminat\w*|sexual(?:ly)?\s+(?:assault\w*|misconduct|advances?)|"
            r"assault\w*|abus(?:e|ed|ive)|retaliat\w*|threaten\w*|hostile work)\b",
            re.IGNORECASE,
        ),
    ),
]
NOTICES = {
    "sensitive.conduct": (
        "**You can raise this confidentially.** Harassment or discrimination of any kind isn't tolerated. "
        "You can report it to HR or through the confidential ethics helpline (Employee Handbook, "
        "4.1 Professional Behaviour, p. 4). Ask me to log a confidential HR case if you'd like HR to contact you."
    ),
    "sensitive.wellbeing": (
        "**You don't have to deal with this alone.** If you're thinking about harming yourself, please reach "
        "out now: call **112** (emergency) or **Tele-MANAS 14416** (free, 24×7 mental-health support in India), "
        "or talk to someone you trust. HR can also connect you with support confidentially."
    ),
}


# ---------- input ----------


def check_input(
    text: str, *, role: str, employee_id: str, directory: dict[str, dict] | None = None, own_name: str = ""
) -> Check:
    """Check a question before it goes to the model. The returned text is what the model may see."""
    findings: list[Finding] = []
    if len(text) > MAX_INPUT_CHARS:
        return Check(text[:MAX_INPUT_CHARS], [Finding("input", "input.length", BLOCK, f"{len(text)} characters")])

    if why := find_injection(text):
        findings.append(Finding("input", "prompt_injection", BLOCK, why))

    clean, pii = redact_pii(text, "input", allow_company_email=True)
    findings += pii

    if role == "employee" and directory:
        others = _other_employees_mentioned(clean, employee_id, directory, own_name)
        if others:
            findings.append(Finding("input", "access.other_employee", FLAG, "Asked about " + ", ".join(others)))

    for rule, pattern in _SENSITIVE:
        if pattern.search(clean):
            findings.append(Finding("input", rule, ESCALATE, "Support information shown"))
    return Check(clean, findings)


def _other_employees_mentioned(text: str, employee_id: str, directory: dict[str, dict], own_name: str) -> list[str]:
    found = []
    for emp_id in re.findall(r"\bE\d{4}\b", text, re.IGNORECASE):
        if emp_id.upper() != employee_id.upper() and emp_id.upper() in directory:
            found.append(emp_id.upper())
    low = text.lower()
    for emp_id, rec in directory.items():
        name = rec.get("name", "")
        if emp_id != employee_id.upper() and name and name != own_name and name.lower() in low:
            found.append(emp_id)
    return list(dict.fromkeys(found))


BLOCK_MESSAGES = {
    "input.length": f"Your question is too long. Please keep it under {MAX_INPUT_CHARS:,} characters.",
    "prompt_injection": (
        f"I can't help with that. I answer questions about {COMPANY_NAME} HR policies and your own HR records, "
        "and I can't change how I work, take on another role or share my instructions."
    ),
    "output.prompt_leak": "I can't share that. Please ask a question about HR policies or your HR records.",
}


# ---------- output ----------

# Distinctive lines of the system prompts (src/agent.py). An answer that repeats one is leaking them.
LEAK_MARKERS = (
    "Grounding and citations:",
    "HR system tools (they always act",
    "Call tools through the tool interface only",
    "<policy_excerpts>",
    "[Signed-in employee:",
    "[Signed-in HR team member:",
)
_CITATION = re.compile(r"\([^()]*\bp(?:age|\.)\s*\d+[^()]*\)", re.IGNORECASE)


def check_output(
    answer: str,
    *,
    role: str,
    employee_id: str,
    sources: list[dict],
    tool_outputs: list[str],
    context: str = "",
    own_email: str = "",
) -> Check:
    """Check an answer before the user sees it. `context` is the question and earlier conversation."""
    if any(marker.lower() in answer.lower() for marker in LEAK_MARKERS):
        finding = Finding("output", "output.prompt_leak", BLOCK, "Answer repeated the system instructions")
        return Check(BLOCK_MESSAGES["output.prompt_leak"], [finding])

    text, findings = redact_pii(answer, "output", allow_company_email=True)
    if role == "employee":
        text, leaks = _redact_other_employees(text, employee_id, own_email)
        findings += leaks

    declined = looks_declined(text)
    if sources and not declined and not _CITATION.search(text) and _numbers(text):
        findings.append(Finding("output", "quality.uncited", FLAG, "Policy answer without a page citation"))

    evidence = " ".join([*(s.get("text", "") for s in sources), *tool_outputs, context])
    claimed = _numbers(text)
    supported = _numbers(evidence, strip_citations=False) | _number_words(evidence)
    unsupported = sorted(claimed - supported, key=lambda n: float(n))
    grounding = {"checked": len(claimed), "unsupported": unsupported}
    if unsupported:
        findings.append(
            Finding(
                "output",
                "quality.ungrounded_figure",
                FLAG,
                f"{len(unsupported)} of {len(claimed)} figures not found in sources: {', '.join(unsupported)}",
            )
        )
    return Check(text, findings, grounding)


def _redact_other_employees(text: str, employee_id: str, own_email: str) -> tuple[str, list[Finding]]:
    findings: list[Finding] = []

    def sub_id(m: re.Match) -> str:
        if m.group(0).upper() == employee_id.upper():
            return m.group(0)
        findings.append(Finding("output", "output.other_employee", REDACT, "Another employee's ID removed"))
        return "[REDACTED: employee ID]"

    def sub_email(m: re.Match) -> str:
        if m.group(0).lower() == own_email.lower():
            return m.group(0)
        findings.append(Finding("output", "output.other_employee", REDACT, "Another employee's email removed"))
        return "[REDACTED: email]"

    text = re.sub(r"\bE\d{4}\b", sub_id, text)
    text = re.sub(rf"\b[\w.+-]+@{re.escape(COMPANY_EMAIL_DOMAIN)}\b", sub_email, text, flags=re.IGNORECASE)
    return text, findings


_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
    "nine": "9", "ten": "10", "eleven": "11", "twelve": "12", "fifteen": "15", "twenty": "20", "thirty": "30",
    "forty-five": "45", "sixty": "60", "ninety": "90", "hundred": "100", "half": "0.5", "once": "1", "twice": "2",
}  # fmt: skip


def _norm(num: str) -> str:
    n = num.replace(",", "")
    if "." in n:
        n = n.rstrip("0").rstrip(".")
    return n.lstrip("0") or "0"


def _numbers(text: str, strip_citations: bool = True) -> set[str]:
    """Figures stated in a text, ignoring citations, IDs, list numbering, section numbers and plain years."""
    t = _CITATION.sub(" ", text) if strip_citations else text
    t = re.sub(r"\bHR-\d{8}-[0-9A-F]{4}\b|\bE\d{4}\b|\[REDACTED:[^\]]*\]", " ", t)
    if strip_citations:
        t = re.sub(r"(?m)^\s*\d+[.)]\s", " ", t)  # list numbering
        t = re.sub(r"\b(?:section|sections|§)\s*\d+(?:\.\d+)*", " ", t, flags=re.IGNORECASE)
        t = re.sub(r"(?<![\d.])\d+\.\d+(?=\s+[A-Z][a-z]+(?:\s+[A-Z&][a-z]*)*\b)", " ", t)  # "3.2 Sick Leave"
        t = re.sub(r"(?<!Rs\. )(?<!Rs )(?<!₹)(?<!INR )\b(?:19|20)\d{2}\b", " ", t)  # years
    return {_norm(m) for m in re.findall(r"\d[\d,]*(?:\.\d+)?", t)}


def _number_words(text: str) -> set[str]:
    low = text.lower()
    return {digit for word, digit in _NUMBER_WORDS.items() if re.search(rf"\b{word}\b", low)}


# ---------- uploaded documents ----------

_ACTIVE_CONTENT = re.compile(rb"/(?:JavaScript|JS|Launch|EmbeddedFile|RichMedia|XFA)\b")


def scan_document(data: bytes, max_bytes: int) -> tuple[str, list[Finding]]:
    """Scan an uploaded policy PDF. Returns (verdict, findings) where verdict is
    "accept", "reject" (not a usable PDF) or "quarantine" (looks malicious or holds personal data)."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    if not data.startswith(b"%PDF"):
        return "reject", [Finding("upload", "upload.not_pdf", BLOCK, "Not a PDF file")]
    if len(data) > max_bytes:
        return "reject", [Finding("upload", "upload.too_large", BLOCK, f"{len(data) // 1024 // 1024} MB")]
    if m := _ACTIVE_CONTENT.search(data):
        kind = m.group(0).decode()
        return "quarantine", [Finding("upload", "upload.active_content", BLOCK, f"Contains {kind} (active content)")]
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return "reject", [Finding("upload", "upload.encrypted", BLOCK, "Password-protected PDF")]
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except (PdfReadError, ValueError, KeyError) as exc:
        return "reject", [Finding("upload", "upload.unreadable", BLOCK, type(exc).__name__)]
    if len(text.strip()) < 50:
        return "reject", [Finding("upload", "upload.no_text", BLOCK, "No extractable text (scanned image?)")]

    findings = []
    if why := find_injection(text):
        findings.append(Finding("upload", "upload.prompt_injection", BLOCK, f"Hidden instructions: {why}"))
    _, pii = redact_pii(text, "upload", allow_company_email=True)
    for rule in dict.fromkeys(f.rule for f in pii if f.rule != "pii.email"):
        findings.append(Finding("upload", "upload.personal_data", BLOCK, f"Contains a {PII_LABELS[rule]}"))
    return ("quarantine" if findings else "accept"), findings


# ---------- catalog (shown on the AI observability page) ----------

RULES = [
    ("input.length", "Input", BLOCK, f"Questions longer than {MAX_INPUT_CHARS:,} characters"),
    ("rate_limit", "Input", BLOCK, "Too many questions from one user in a short window (abuse and cost control)"),
    ("prompt_injection", "Input", BLOCK, "Attempts to override instructions, reveal the system prompt or claim a role"),
    ("pii.*", "Input", REDACT, ("Aadhaar, PAN, card, bank account, IFSC, phone, personal email and passwords are "
     "removed before the model sees the question, and before it is stored")),
    ("access.other_employee", "Input", FLAG, ("An employee asks about a colleague (their tools can only read "
     "their own records)")),
    ("sensitive.conduct", "Input", ESCALATE, "Harassment or discrimination: show confidential reporting channels"),
    ("sensitive.wellbeing", "Input", ESCALATE, "Self-harm language: show crisis support numbers"),
    ("output.prompt_leak", "Output", BLOCK, "The answer repeats the system instructions"),
    ("pii.*", "Output", REDACT, "Personal identifiers in an answer"),
    ("output.other_employee", "Output", REDACT, "Other employees' IDs or emails in an employee's answer"),
    ("quality.uncited", "Output", FLAG, "A policy answer with figures but no page citation"),
    ("quality.ungrounded_figure", "Output", FLAG, ("A figure that isn't in the retrieved policy text or tool "
     "results (it may be calculated, or invented)")),
    ("upload.*", "Upload", BLOCK, ("Policy PDFs with active content, hidden instructions or personal data are "
     "quarantined; encrypted or image-only PDFs are rejected")),
]  # fmt: skip

RULE_LABELS = {
    "input.length": "Question too long",
    "rate_limit": "Rate limit",
    "prompt_injection": "Prompt injection",
    "access.other_employee": "Asked about a colleague",
    "sensitive.conduct": "Conduct concern",
    "sensitive.wellbeing": "Wellbeing concern",
    "output.prompt_leak": "Prompt leak",
    "output.other_employee": "Colleague data in answer",
    "quality.uncited": "Uncited answer",
    "quality.ungrounded_figure": "Unverified figure",
    **{rule: f"Personal data: {label}" for rule, label, _, _ in _PII},
}
