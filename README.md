# SupportPilot AI

SupportPilot turns a support inbox and a historical ticket export into a review queue. Kelvin Home Appliances has three people handling roughly 1,800 emails a week. This prototype helps them find urgent cases first and reuse evidence-backed drafts for routine status checks. Reviewers verify identity and current status before replying.

[Render demo](https://supportpilot-ai-gflo.onrender.com/) · [Cloudflare Pages demo](https://supportpilot-ai-demo-cot.pages.dev/) · [Offline demo](site/index.html)

![SupportPilot’s offline inbox review, with route totals and the urgent safety case first](docs/review-preview.png)

## Run the demo

Use Python 3.11 or later from the project folder. The original synthetic dataset is included. The demo runs offline with the Python standard library.

```sh
python main.py
```

Open [output/review.html](output/review.html) in a browser. Expand **m11** for the safety decision, search for **SR-40112** to see the three missed-visit emails, then clear the search, filter to **Routine draft** and expand **m24** for a transliterated Hindi example. [decisions.json](output/decisions.json) contains the machine-readable record for every email. [summary.md](output/summary.md) contains the chronological ledger and route counts.

```sh
python -m unittest discover -s tests -v
python main.py --output output-later --as-of 2026-12-12T08:00:00+05:30
```

The second command replays the inbox with a later review cutoff. Once the export age reaches 24 hours, every routine status draft is withheld. The default cutoff is the latest received timestamp, so the bundled replay is reproducible on any day.

## Preview or host the synthetic demo

```sh
python main.py --site
python -m http.server 8000 --bind 127.0.0.1 --directory site
```

Open [the local preview](http://127.0.0.1:8000/). You can also open [site/index.html](site/index.html) directly. For static hosting, use `site/` as the publish directory. The build contains one self-contained HTML file with the synthetic review results. Python is used to rebuild the page. The host only serves the generated file.

- For Cloudflare Pages, upload the generated `site/` directory through [Direct Upload](https://developers.cloudflare.com/pages/get-started/direct-upload/).
- Render publishes `site/` from the [public demo repository](https://github.com/ParthDhote54/supportpilot-ai-demo). To deploy a separate copy of this project, use [render.yaml](render.yaml) as a [Blueprint](https://render.com/docs/blueprint-spec).

The demo bundles Manrope and Fraunces under their open font licenses. The font files, license texts and generated HTML are included for offline use.

## Replay results

The original inbox produced **24 decisions, 8 drafts, 24 review requirements and 0 sends**. All **14 regression tests** passed on Python 3.14.2, including a fresh static build with all 24 messages and resolved template fields. These counts describe one synthetic batch.

| Route | Count | Messages |
| --- | ---: | --- |
| Urgent safety | 1 | m11 |
| Human escalation | 9 | m01, m03, m07, m08, m12, m13, m15, m20, m23 |
| Finance routing | 3 | m02, m06, m18 |
| Clarification | 2 | m14, m21 |
| Routine draft | 8 | m04, m05, m09, m10, m17, m19, m22, m24 |
| Non-support | 1 | m16 |

## Design

```mermaid
flowchart LR
    A[Validate inbox and export] --> B[Extract exact references]
    B --> C[Look up snapshot and link related mail]
    C --> D[Apply risk and freshness rules]
    D --> E[Draft from verified fields when eligible]
    E --> F[Export decisions for human review]
```

- **Wrong ticket** — Normalize complete five-digit service references and reject ambiguous or conflicting records. Missing evidence goes to clarification when a service lookup is needed. Links among emails are review leads. Earlier related routine drafts are withheld so a reviewer can consolidate after confirming identity.
- **False promises** — Use a fixed template with the export timestamp and allow-listed fields. Drafting stops for stale records, a passed visit window, closed tickets or uncertain language. The 24-hour cutoff is a prototype assumption. Visit windows use the export’s local offset.
- **Missed escalations or privacy exposure** — Apply risk rules before routine drafting. Detect contact and identity data, and replace customer subjects and bodies with controlled summaries in all reports. The application has no send, ticket-write, payment or model integration. These rules cover the supplied cases and can miss unfamiliar wording, disguised identifiers and languages. There is no attachment processing or live identity check.

The planning pass found one expired technician window with three emails, one second scheduling request, a closed repeat-defect ticket, a closed ticket tied to a conduct complaint, one partial reference and one exact reference absent from the export. Returns, vendor payment, warranty documents, cancellation and installation required evidence or procedures beyond the export. Exact lookup, ordered rules and templates covered the useful first release, so the plan dropped model calls, persistence and a separate frontend.

## From replay to 1,800 emails per week

- Ingest incrementally from the shared mailbox with a cursor and checkpoint only after durable storage. Deduplicate on mailbox and provider message ID. Retries should update the existing case and keep its event history.
- Fetch live ticket and order details with scoped read access, verify sender authorization against the customer record and require reviewer approval before any external action. Use authoritative thread IDs when available.
- Give safety, restricted documents, finance and routine cases separate queues with owners and response targets. Log policy version, evidence timestamp, routing changes, approvals and sends. Monitor ingestion lag, stale evidence, queue age, route overrides and privacy incidents. Restrict access, encrypt stored data and apply a retention schedule.
- Model API expenditure is **zero** for the prototype. For illustrative staffing, 1,800 emails at an assumed 3 minutes of review each is 90 staff-hours a week. At an assumed ₹400 per staff-hour, that is ₹36,000 per week in review time, before follow-up work and infrastructure. Both inputs are planning assumptions. Measure review time and routing overrides on real traffic before estimating savings or expanding automation.

See [CLIENT_NOTE.md](CLIENT_NOTE.md) for the client handoff. The unmodified [assignment dataset](https://hiring.id8devhub.com/datasets/client-inbox.json) contains 24 synthetic emails and 13 synthetic ticket records. It is bundled in [data/client-inbox.json](data/client-inbox.json).
