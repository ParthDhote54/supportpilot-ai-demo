"""Render reports from the structured decision projection, never from raw mail."""

import json
import os
from base64 import b64encode
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from html import escape
from pathlib import Path
from string import Template
from tempfile import NamedTemporaryFile

from .policy import ROUTE_LABELS
from .workflow import FRESHNESS_LABELS, Decision


RISK_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
ASSETS = Path(__file__).with_name("assets")


def _local_timestamp(value: str) -> str:
    return datetime.fromisoformat(value).isoformat(sep=" ", timespec="minutes")


def _row(decision: Decision, expanded: bool) -> str:
    evidence = decision.evidence
    fields = evidence["ticket_fields"]
    reasons = "".join(f"<li>{escape(reason)}</li>" for reason in decision.decision_reasons)
    reference = escape(decision.ticket_reference or "—")
    freshness = escape(FRESHNESS_LABELS[evidence["freshness"]])
    timestamp = escape(_local_timestamp(decision.received_at))
    label = escape(ROUTE_LABELS[decision.routing_decision])
    message_id = escape(decision.message_id)
    search_reference = escape(decision.ticket_reference or "")
    summary = escape(decision.safe_summary)
    action = escape(decision.suggested_next_action)
    risk = escape(decision.risk_level)
    route = escape(decision.routing_decision)

    facts = ""
    if fields:
        status = escape(fields["status"].replace("_", " ").capitalize())
        facts = f"<dt>Recorded status</dt><dd>{status}</dd>"
        if fields["visit_date"]:
            slot = " · " + "–".join(fields["slot"]) if fields["slot"] else ""
            facts += f'<dt>Recorded visit</dt><dd>{escape(fields["visit_date"] + slot)}</dd>'
    related = "".join(
        f'<a href="#{escape(item["message_id"])}" title="{escape(", ".join(signal.replace("_", " ") for signal in item["signals"]))}">'
        f'{escape(item["message_id"])}</a>' for item in decision.related_messages
    )
    related_html = f'<p class="related"><strong>Possibly related</strong> {related}</p>' if related else ""
    reply_html = '<p class="withheld">No reply draft for this decision.</p>'
    if decision.proposed_reply:
        language = "Transliterated Hindi" if decision.language == "hi-Latn" else "English"
        reply_html = (f'<div class="draft"><h4>Proposed reply <span>{language}</span></h4>'
                      f'<p lang="{escape(decision.language)}">{escape(decision.proposed_reply)}</p></div>')
    return f"""
<details class="decision" id="{message_id}" data-route="{route}" data-reference="{search_reference}"{' open' if expanded else ''}>
  <summary>
    <div class="case"><span class="case-id">{message_id}</span><div><span class="subject">{summary}</span>
      <span class="secondary received"><time datetime="{escape(decision.received_at)}">{timestamp}</time></span></div></div>
    <div class="reference"><span>{reference}</span><span class="secondary">{freshness}</span></div>
    <span class="route-pill {risk}">{label}</span><span class="chevron" aria-hidden="true"></span>
  </summary>
  <div class="detail">
    <div class="detail-grid">
      <div><h4>Decision reasons</h4><ul>{reasons}</ul></div>
      <div><h4>Ticket evidence</h4><dl><dt>Export freshness</dt><dd>{freshness}</dd>{facts}</dl></div>
    </div>
    <div class="next"><h4>Reviewer action</h4><p>{action}</p></div>
    {related_html}{reply_html}
  </div>
</details>"""


def render_html(decisions: list[Decision]) -> str:
    counts = Counter(decision.routing_decision for decision in decisions)
    ordered = sorted(decisions, key=lambda row: (RISK_ORDER[row.risk_level], datetime.fromisoformat(row.received_at)))
    metrics = "".join(f'<div><span>{escape(label)}</span><strong>{counts[route]}</strong></div>'
                      for route, label in ROUTE_LABELS.items())
    options = "".join(f'<option value="{route}">{escape(label)} ({counts[route]})</option>'
                      for route, label in ROUTE_LABELS.items())
    evidence = decisions[0].evidence
    template = Template(Path(__file__).with_name("review_template.tmpl").read_text(encoding="utf-8"))
    return template.substitute(
        total=len(decisions), metrics=metrics, options=options,
        manrope_font=b64encode((ASSETS / "manrope-latin.woff2").read_bytes()).decode("ascii"),
        fraunces_font=b64encode((ASSETS / "fraunces-latin.woff2").read_bytes()).decode("ascii"),
        font_notices="\n\n".join(escape((ASSETS / name).read_text(encoding="utf-8"), quote=False)
                                 for name in ("manrope-OFL.txt", "fraunces-OFL.txt")),
        rows="\n".join(_row(row, index == 0) for index, row in enumerate(ordered)),
        exported_at=escape(_local_timestamp(evidence["exported_at"])),
        evaluated_at=escape(_local_timestamp(evidence["evaluated_at"])),
    )


def render_summary(decisions: list[Decision]) -> str:
    counts = Counter(decision.routing_decision for decision in decisions)
    evidence = decisions[0].evidence
    lines = ["# SupportPilot AI inbox summary", "", "Synthetic inbox replay. **No emails sent.**",
             "", f"- Messages processed — {len(decisions)}", f"- Ticket export — {evidence['exported_at']}",
             f"- Review cutoff — {evidence['evaluated_at']}", "", "| Route | Count |", "| --- | ---: |"]
    lines.extend(f"| {label} | {counts[route]} |" for route, label in ROUTE_LABELS.items())
    lines.extend(["", "## Chronological decision ledger", "",
                  "| Message | Service reference | Route | Reason |", "| --- | --- | --- | --- |"])
    for decision in decisions:
        reason = " ".join(decision.decision_reasons)
        route = ROUTE_LABELS[decision.routing_decision]
        lines.append(f"| {decision.message_id} | {decision.ticket_reference or '—'} | {route} | {reason} |")
    return "\n".join(lines) + "\n"


def write_reports(decisions: list[Decision], output: Path) -> None:
    reports = {
        "decisions.json": json.dumps([asdict(decision) for decision in decisions], ensure_ascii=False, indent=2) + "\n",
        "review.html": render_html(decisions),
        "summary.md": render_summary(decisions),
    }
    for name, contents in reports.items():
        _write_text(output / name, contents)


def write_site(decisions: list[Decision], output: Path) -> None:
    """Build the public demo as a single self-contained HTML file."""
    _write_text(output / "index.html", render_html(decisions))


def _write_text(path: Path, contents: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as temporary:
        pending = Path(temporary.name)
        try:
            temporary.write(contents.encode("utf-8"))
            temporary.close()
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)
