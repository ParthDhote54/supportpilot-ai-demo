"""Validate the entire batch before a decision can be published."""

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path


class DatasetError(ValueError):
    """A safe validation error that excludes payload values."""


MESSAGE_ID = re.compile(r"m[0-9]{2,8}")
TICKET_ID = re.compile(r"SR(?:[ \t]*-[ \t]*|[ \t]*)([0-9]{5})", re.IGNORECASE | re.ASCII)
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
SLOT = re.compile(r"([0-9]{2}:[0-9]{2})-([0-9]{2}:[0-9]{2})")
STATUSES = frozenset({"scheduled", "awaiting_part", "unassigned", "awaiting_documents", "closed"})


@dataclass(frozen=True)
class Message:
    id: str
    received: datetime
    subject: str
    body: str


@dataclass(frozen=True)
class Ticket:
    id: str
    status: str
    visit_date: date | None
    slot: tuple[time, time] | None


@dataclass(frozen=True)
class Dataset:
    messages: tuple[Message, ...]
    exported_at: datetime
    tickets: dict[str, Ticket]


def _object(fields):
    result = {}
    for key, value in fields:
        if key in result:
            raise DatasetError("JSON has a duplicate field.")
        result[key] = value
    return result


def _field(record, key, expected_type, location):
    if not isinstance(record, dict) or key not in record or not isinstance(record[key], expected_type):
        raise DatasetError(f"{location} has an invalid or missing {key} field.")
    return record[key]


def parse_timestamp(value: str) -> datetime:
    if isinstance(value, str) and TIMESTAMP.fullmatch(value):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass
    raise DatasetError("Expected an ISO 8601 timestamp with an explicit offset.")


def normalize_ticket(value: str) -> str | None:
    match = TICKET_ID.fullmatch(value.strip())
    return f"SR-{match[1]}" if match else None


def _read_ticket(record, location):
    ticket_id = normalize_ticket(_field(record, "ticket", str, location))
    if ticket_id is None:
        raise DatasetError(f"{location} has an invalid service reference.")
    product = _field(record, "product", str, location)
    status = _field(record, "status", str, location)
    date_text = _field(record, "visit_date", (str, type(None)), location)
    slot_text = _field(record, "slot", (str, type(None)), location)
    if not product.strip() or status not in STATUSES:
        raise DatasetError(f"{location} has an unsupported status or missing product.")

    try:
        if date_text is not None and not DATE.fullmatch(date_text):
            raise ValueError
        visit_date = date.fromisoformat(date_text) if date_text is not None else None
        slot = None
        if slot_text is not None:
            match = SLOT.fullmatch(slot_text)
            if not match or visit_date is None:
                raise ValueError
            start, end = time.fromisoformat(match[1]), time.fromisoformat(match[2])
            if start >= end:
                raise ValueError
            slot = (start, end)
    except ValueError:
        raise DatasetError(f"{location} has an invalid visit date or time window.") from None
    if (status == "scheduled" and visit_date is None) or (
        status in {"awaiting_part", "unassigned", "awaiting_documents"} and visit_date is not None
    ):
        raise DatasetError(f"{location} has conflicting status and schedule fields.")
    return Ticket(ticket_id, status, visit_date, slot)


def load_dataset(path: Path) -> Dataset:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_object)
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise DatasetError("Could not read the input as UTF-8 JSON.") from None

    messages = {}
    for index, record in enumerate(_field(data, "inbox", list, "dataset"), 1):
        location = f"inbox row {index}"
        message_id = _field(record, "id", str, location)
        if not MESSAGE_ID.fullmatch(message_id) or message_id in messages:
            raise DatasetError(f"{location} has an invalid or duplicate message ID.")
        try:
            received = parse_timestamp(_field(record, "received", str, location))
        except DatasetError:
            raise DatasetError(f"{location} has an invalid or missing received timestamp.") from None
        subject = _field(record, "subject", str, location)
        body = _field(record, "body", str, location)
        if not (subject.strip() or body.strip()):
            raise DatasetError(f"{location} has no message text.")
        messages[message_id] = Message(message_id, received, subject, body)

    export = _field(data, "open_tickets_export", dict, "dataset")
    exported_at = parse_timestamp(_field(export, "exported_at", str, "ticket export"))
    tickets = {}
    for index, record in enumerate(_field(export, "tickets", list, "ticket export"), 1):
        ticket = _read_ticket(record, f"ticket row {index}")
        if ticket.id in tickets:
            raise DatasetError(f"ticket row {index} duplicates a normalized ticket ID.")
        tickets[ticket.id] = ticket

    if not messages:
        raise DatasetError("The inbox is empty.")
    ordered = tuple(sorted(messages.values(), key=lambda message: (message.received, message.id)))
    return Dataset(ordered, exported_at, tickets)
