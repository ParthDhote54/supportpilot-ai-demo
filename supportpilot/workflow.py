"""Group a chronological inbox replay and build reviewer-only decisions."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from .ingestion import Dataset, DatasetError, Message, Ticket
from .policy import (
    FOLLOW_UP, HINDI, NON_LATIN_LETTERS, REPLY_PREFIX, SERVICE_STATUS,
    Route, Rule, extract_reference, matching_rules, sensitive_types,
)


MAX_SNAPSHOT_AGE = timedelta(hours=24)
GENERIC_SUBJECTS = {"", "status", "status please", "update", "service request", "help", "question"}
REFERENCE_REASONS = {
    "missing": "No service reference was found.",
    "incomplete_or_invalid": "The service reference is incomplete or invalid.",
    "ambiguous": "The email contains conflicting service references.",
}
FRESHNESS_LABELS = {
    "historical": "Historical snapshot",
    "no_reference": "No exact reference",
    "not_in_export": "Ticket absent from snapshot",
    "export_after_message": "Snapshot postdates the message",
    "snapshot_stale": "Snapshot is at least 24 hours old",
    "visit_window_passed": "Recorded visit window has ended",
}
SERVICE_ESCALATIONS = {"product_safety", "legal_complaint", "suspected_misconduct", "cancellation_request"}


@dataclass(frozen=True)
class TriageInput:
    message: Message
    reference: str | None
    reference_state: str
    language: str
    rules: list[Rule]
    sensitive: list[str]
    is_status: bool


@dataclass
class Decision:
    message_id: str
    received_at: str
    detected_intent: str
    safe_summary: str
    language: str
    ticket_reference: str | None
    routing_decision: Route
    risk_level: str
    decision_reasons: list[str]
    evidence: dict
    proposed_reply: str | None
    human_review_required: bool
    related_messages: list[dict]
    sensitive_data_types: list[str]
    suggested_next_action: str


def _inspect(message: Message) -> TriageInput:
    text = f"{message.subject}\n{message.body}"
    reference, state = extract_reference(text)
    sensitive = sensitive_types(text)
    # Treat scripts outside the supported templates as uncertain. This is a heuristic.
    language = "uncertain" if NON_LATIN_LETTERS.search(text) else "hi-Latn" if HINDI.search(text) else "en"
    return TriageInput(message, reference, state, language, matching_rules(text, sensitive), sensitive,
                       bool(SERVICE_STATUS.search(text)))


def _related_messages(inputs: list[TriageInput]) -> dict[str, dict[str, set[str]]]:
    links = defaultdict(lambda: defaultdict(set))
    by_reference = defaultdict(list)
    by_subject = defaultdict(list)

    def link(left: str, right: str, reason: str) -> None:
        links[left][right].add(reason)
        links[right][left].add(reason)

    for item in inputs:
        message = item.message
        if item.reference:
            for prior in by_reference[item.reference]:
                link(message.id, prior, "shared_service_reference")
            by_reference[item.reference].append(message.id)

        subject = " ".join(REPLY_PREFIX.sub("", message.subject).casefold().split())
        if subject in GENERIC_SUBJECTS:
            continue
        if REPLY_PREFIX.match(message.subject) or FOLLOW_UP.search(message.body):
            compatible = [prior for prior in by_subject[subject]
                          if not prior.reference or not item.reference or prior.reference == item.reference]
            if len(compatible) == 1:
                link(message.id, compatible[0].message.id, "possible_follow_up")
            elif item.reference:
                for prior in compatible:
                    if prior.reference == item.reference:
                        link(message.id, prior.message.id, "possible_follow_up")
        by_subject[subject].append(item)
    return links


def _evidence(item: TriageInput, ticket: Ticket | None, exported_at: datetime, as_of: datetime) -> dict:
    if not item.reference:
        freshness = "no_reference"
    elif ticket is None:
        freshness = "not_in_export"
    elif exported_at > item.message.received:
        freshness = "export_after_message"
    elif as_of - exported_at >= MAX_SNAPSHOT_AGE:
        freshness = "snapshot_stale"
    elif ticket.status == "scheduled" and ticket.visit_date:
        end_time = ticket.slot[1] if ticket.slot else time.max
        end = datetime.combine(ticket.visit_date, end_time, tzinfo=exported_at.tzinfo)
        freshness = "visit_window_passed" if end <= as_of else "historical"
    else:
        freshness = "historical"

    fields = None
    if ticket:
        fields = {
            "status": ticket.status,
            "visit_date": ticket.visit_date.isoformat() if ticket.visit_date else None,
            "slot": [value.strftime("%H:%M") for value in ticket.slot] if ticket.slot else None,
        }
    return {"source": "open_tickets_export", "exported_at": exported_at.isoformat(),
            "evaluated_at": as_of.isoformat(), "freshness": freshness, "ticket_fields": fields}


def _draft(reference: str, evidence: dict, language: str) -> str:
    fields = evidence["ticket_fields"]
    timestamp = datetime.fromisoformat(evidence["exported_at"]).isoformat(sep=" ", timespec="minutes")
    status = fields["status"]
    hindi = language == "hi-Latn"
    if status == "scheduled":
        date_text = datetime.fromisoformat(fields["visit_date"]).strftime("%d %b %Y")
        window = "–".join(fields["slot"]) if fields["slot"] else ""
        if hindi:
            schedule = f"{date_text}, {window}" if window else date_text
            fact = f"Visit {schedule} ke liye darj thi."
        else:
            schedule = f"{date_text} ({window}, local time)" if window else date_text
            fact = f"A visit was listed for {schedule}."
    elif status == "awaiting_part":
        fact = ("Part ka intezar tha aur visit ki tareekh darj nahi thi." if hindi
                else "The ticket was awaiting a part and had no visit date listed.")
    else:
        fact = ("Technician assign nahi hua tha aur visit ki tareekh darj nahi thi." if hindi
                else "The ticket was unassigned and had no visit date listed.")

    if hindi:
        return (f"Namaste, {reference} ke liye sampark karne ka dhanyavaad. "
                f"{timestamp} ke service record ke mutabik: {fact} "
                "Maujooda sthiti ki pushti ke liye service team se jaanch zaroori hai.")
    return (f"Hello, thanks for contacting us about {reference}. In the service record from {timestamp}: {fact} "
            "The service team needs to verify the current status.")


def _decide(item: TriageInput, evidence: dict, related: list[dict], inputs_by_id: dict[str, TriageInput]) -> Decision:
    message = item.message
    freshness = evidence["freshness"]
    ticket_fields = evidence["ticket_fields"]
    route, risk = Route.HUMAN, "medium"
    intent, summary = "unclear_request", "Support request needs review"
    reasons = ["The message does not match a supported routine request."]
    action = "Read the original in the support inbox and choose the appropriate queue."
    draft = None

    if item.rules:
        rule = item.rules[0]
        intent, summary, route, risk = rule.intent, rule.summary, rule.route, rule.risk
        reasons = [matched.reason for matched in item.rules]
        action = rule.action
        if ticket_fields and ticket_fields["status"] == "closed" and intent in {
            "legal_complaint", "service_complaint", "suspected_misconduct"
        }:
            reasons.append("The snapshot shows a closed ticket, but the customer reports a concern after service.")
    elif item.is_status or item.reference_state != "missing":
        intent, summary = "service_status", "Service status or visit timing"
        if item.reference_state in REFERENCE_REASONS:
            route = Route.CLARIFY
            reasons = [REFERENCE_REASONS[item.reference_state]]
            action = "Ask for one complete service reference before checking or disclosing ticket details."
        elif freshness == "not_in_export":
            route = Route.CLARIFY
            reasons = ["The exact reference does not exist in the supplied ticket export."]
            action = "Confirm the reference and check the live service system before sharing any details."
        elif freshness != "historical":
            reasons = [f"{FRESHNESS_LABELS[freshness]}. A current status needs verification."]
            action = "Check the live service system and confirm the requester before providing an update."
        elif item.language == "uncertain" or not item.is_status:
            reasons = ["The wording is outside the supported status templates."]
            action = "Ask a reviewer to confirm the intent and language before replying."
        elif ticket_fields["status"] in {"closed", "awaiting_documents"}:
            reasons = ["This status requires context or a secure documents process beyond the snapshot."]
            action = "Verify the requester and review the live record and approved handling procedure."
        else:
            route, risk = Route.ROUTINE, "low"
            reasons = ["An exact service reference matched a supported status in the historical snapshot."]
            action = "Verify the requester and live service status, then review the draft before replying."
            draft = _draft(item.reference, evidence, item.language)

    if related:
        others = [inputs_by_id[entry["message_id"]] for entry in related]
        if intent in {"service_status", "service_complaint"}:
            has_escalated_complaint = any(
                rule.intent == "service_complaint" for candidate in (item, *others) for rule in candidate.rules
            )
            later = [other for other in others if (other.message.received, other.message.id) > (message.received, message.id)]
            if has_escalated_complaint and route in {Route.HUMAN, Route.ROUTINE}:
                route, risk, draft = Route.HUMAN, "high", None
                reasons.append("Related messages include an unresolved service complaint.")
                action = "Have the service lead verify identity, investigate the related emails and coordinate one update."
            elif route == Route.ROUTINE and any(rule.intent in SERVICE_ESCALATIONS for other in others
                                               for rule in other.rules):
                route, risk, draft = Route.HUMAN, "high", None
                reasons.append("A potentially related email has a high-risk service issue.")
                action = "Ask the assigned escalation lead to verify the relationship and coordinate the update."
            elif route == Route.ROUTINE and later:
                route, risk, draft = Route.HUMAN, "medium", None
                reasons.append("A newer potentially related email is available for consolidated review.")
                action = "Review alongside the newer email. Confirm that both belong to the same requester before consolidating."
        reasons.append("Related messages are review leads. Shared references do not verify sender identity.")

    return Decision(message.id, message.received.isoformat(), intent, summary, item.language, item.reference,
                    route, risk, reasons, evidence, draft, True, related, item.sensitive, action)


def triage(dataset: Dataset, as_of: datetime | None = None) -> list[Decision]:
    latest_message = dataset.messages[-1].received
    as_of = as_of if as_of is not None else latest_message
    if as_of.utcoffset() is None or as_of < latest_message:
        raise DatasetError("The review cutoff must have an offset and be at or after the latest message.")

    inputs = [_inspect(message) for message in dataset.messages]
    inputs_by_id = {item.message.id: item for item in inputs}
    order = {item.message.id: index for index, item in enumerate(inputs)}
    links = _related_messages(inputs)
    decisions = []
    for item in inputs:
        neighbors = links[item.message.id]
        related = [{"message_id": other, "signals": sorted(neighbors[other])}
                   for other in sorted(neighbors, key=order.__getitem__)]
        ticket = dataset.tickets.get(item.reference)
        evidence = _evidence(item, ticket, dataset.exported_at, as_of)
        decisions.append(_decide(item, evidence, related, inputs_by_id))
    return decisions
