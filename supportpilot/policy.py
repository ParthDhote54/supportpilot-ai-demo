"""Exact matching and ordered rules for untrusted email text."""

import re
from dataclasses import dataclass
from enum import StrEnum

from .ingestion import normalize_ticket


class Route(StrEnum):
    SAFETY = "urgent_safety_escalation"
    HUMAN = "human_escalation"
    FINANCE = "finance_routing"
    CLARIFY = "clarification_required"
    ROUTINE = "routine_reply_draft"
    NON_SUPPORT = "non_support"


ROUTE_LABELS = {
    Route.SAFETY: "Urgent safety",
    Route.HUMAN: "Human escalation",
    Route.FINANCE: "Finance routing",
    Route.CLARIFY: "Clarification",
    Route.ROUTINE: "Routine draft",
    Route.NON_SUPPORT: "Non-support",
}


@dataclass(frozen=True)
class Rule:
    intent: str
    summary: str
    pattern: re.Pattern[str]
    route: Route
    risk: str
    reason: str
    action: str


def _rule(intent, summary, pattern, route, risk, reason, action):
    return Rule(intent, summary, re.compile(pattern, re.IGNORECASE), route, risk, reason, action)


SAFETY = _rule(
    "product_safety", "Possible appliance safety incident",
    r"\b(?:burn(?:ing|t)|smok(?:e|ing)|sparks?|spark(?:ed|ing)|fire|electrocut\w*|"
    r"(?:electric(?:al)? )?shock(?:ed)?|gas leak|safe to use|injur\w*|overheat\w*)\b",
    Route.SAFETY, "critical",
    "The message describes a possible appliance hazard.",
    "Alert the product safety lead immediately and follow the approved incident procedure.",
)

SENSITIVE = _rule(
    "sensitive_information", "Sensitive information in the message",
    r"\b(?:aadha?ar|passport|ssn|social security|government id|pan (?:card|number)|credit card number)\b",
    Route.HUMAN, "high",
    "The message contains contact or identity data, or refers to sensitive documents.",
    "Use the restricted support queue. Verify what documentation is needed and use the approved secure channel.",
)

RULES = (
    _rule("legal_complaint", "Repeat defect and legal complaint",
          r"\b(?:consumer (?:forum|court)|legal action|lawyer|attorney|lawsuit|sue|regulator)\b",
          Route.HUMAN, "high", "The sender raises a legal or regulatory complaint.",
          "Escalate to the complaints lead for investigation and approved handling."),
    _rule("suspected_misconduct", "Technician conduct or unexpected charge",
          r"\b(?:misconduct|bribe|fraud|harass\w*|rude|wrong technician behavio[u]?r|extra (?:in )?cash|off.the.books)\b",
          Route.HUMAN, "high", "The sender reports possible technician misconduct or an unauthorized charge.",
          "Ask the service lead to investigate the visit and verify any approved charges."),
    _rule("refund_request", "Refund request or status check",
          r"\b(?:refund\w*|money back|reimburse\w*|chargeback)\b",
          Route.FINANCE, "high", "The service export contains no verified refund or return records.",
          "Verify the requester and order in the returns or payment system. Route to the refunds queue."),
    _rule("cancellation_request", "Service cancellation request",
          r"\b(?:cancel\w*|call off)\b",
          Route.HUMAN, "high", "Cancellation requires authorization and a live service check.",
          "Verify the requester and current visit in the service system before processing any change."),
    _rule("vendor_invoice", "Vendor invoice or payment reminder",
          r"\b(?:overdue\b.{0,50}\bpayment|invoice\b.{0,50}\b(?:payment|overdue)|arrange payment|payable)\b",
          Route.FINANCE, "medium", "Vendor invoices require accounts payable verification.",
          "Route to accounts payable to verify vendor identity and invoice status independently."),
    _rule("payment_query", "Payment or billing query",
          r"\b(?:pay|payment|bill(?:ed|ing)?|charged|where is (?:my |the )?invoice|send (?:my |the )?invoice)\b",
          Route.FINANCE, "medium", "The service snapshot cannot verify billing or payment details.",
          "Route to billing and verify the requester and transaction in the payment system."),
    _rule("warranty_claim", "Warranty or warranty documents",
          r"\b(?:warranty|guarantee claim)\b",
          Route.HUMAN, "medium", "The export cannot establish eligibility or validate documents.",
          "Verify warranty eligibility and use the approved documents process."),
    _rule("service_complaint", "Recurring defect or missed service",
          r"\b(?:leak\w*|no.show|missed (?:visit|appointment)|never (?:arrived|showed up)|"
          r"broken again|failed repair|still nobody|third (?:mail|visit)|very disappointed)\b",
          Route.HUMAN, "high", "The sender reports an unresolved defect, missed visit or repeat complaint.",
          "Ask the service lead to investigate the visit or defect and coordinate the next update."),
    _rule("new_installation", "New installation request",
          r"\binstallation\b",
          Route.HUMAN, "medium", "The snapshot does not contain an installation intake process.",
          "Route to installation intake for verified booking instructions."),
    _rule("sales_outreach", "Sales or partnership outreach",
          r"\b(?:partnership|sales (?:pitch|demo)|show you how we can|book a demo)\b",
          Route.NON_SUPPORT, "low", "The message appears to be commercial outreach.",
          "Review for the business inbox or archive under the team’s triage process."),
)

CONTACT_PATTERNS = {
    "email_address": re.compile(r"[\w.+%'-]+@[\w-]+(?:\.[\w-]+)+"),
    "identity_number": re.compile(r"(?<![\w+])(?:\d{12}|\d{4}[ -]\d{4}[ -]\d{4})(?![\w-])"),
    "phone_number": re.compile(r"(?<![\w-])\+?\(?\d(?:[ .()\-]*\d){9,14}(?![\w-])"),
}
REFERENCE_TOKEN = re.compile(
    r"(?<!\w)SR(?:[ \t-]*(?=[0-9])|[ \t]*-[ \t]*(?=[A-Z0-9]))"
    r"[A-Z0-9_]+(?:[/-][A-Z0-9_]+|\.[0-9]+)*(?:[ \t]+[0-9]{3,}(?!\w))?(?!\w)",
    re.IGNORECASE,
)
SERVICE_STATUS = re.compile(
    r"\b(?:status|any update|service date|technician|visit|scheduled|confirm\w*|when|kab)\b", re.IGNORECASE
)
HINDI = re.compile(r"\b(?:kab|aayega|aayegi|hoga|batao|bhaiya|mera|meri)\b", re.IGNORECASE)
NON_LATIN_LETTERS = re.compile(r"[^\W\d_A-Za-z]", re.UNICODE)
FOLLOW_UP = re.compile(r"\b(?:following up|follow.up|earlier (?:mail|email)|again|third mail)\b", re.IGNORECASE)
REPLY_PREFIX = re.compile(r"^(?:\s*re:\s*)+", re.IGNORECASE)


def extract_reference(text: str) -> tuple[str | None, str]:
    candidates = {match[0] for match in REFERENCE_TOKEN.finditer(text)}
    if not candidates:
        return None, "missing"
    normalized = {normalize_ticket(candidate) for candidate in candidates}
    if len(normalized) > 1:
        return None, "ambiguous"
    reference = normalized.pop()
    return (reference, "exact") if reference else (None, "incomplete_or_invalid")


def sensitive_types(text: str) -> list[str]:
    without_ids = CONTACT_PATTERNS["identity_number"].sub(" ", text)
    return [kind for kind, pattern in CONTACT_PATTERNS.items()
            if pattern.search(without_ids if kind == "phone_number" else text)]


def matching_rules(text: str, sensitive: list[str]) -> list[Rule]:
    ordered = (SAFETY, *RULES[:2], SENSITIVE, *RULES[2:])
    return [rule for rule in ordered if rule.pattern.search(text) or (rule is SENSITIVE and sensitive)]
