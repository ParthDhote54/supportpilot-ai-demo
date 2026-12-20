"""Run SupportPilot offline against a local inbox and ticket export."""

import argparse
import sys
from pathlib import Path

from supportpilot.ingestion import DatasetError, load_dataset, parse_timestamp
from supportpilot.reporting import write_reports, write_site
from supportpilot.workflow import triage


ROOT = Path(__file__).resolve().parent


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "data" / "client-inbox.json")
    parser.add_argument("--output", type=Path, help="Destination directory. Defaults to output/ or site/ with --site.")
    parser.add_argument("--site", action="store_true", help="Build only a static index.html for hosting.")
    parser.add_argument("--as-of", help="ISO 8601 cutoff with timezone. Defaults to the latest email (historical replay).")
    args = parser.parse_args()
    try:
        as_of = parse_timestamp(args.as_of) if args.as_of else None
        dataset = load_dataset(args.input)
        decisions = triage(dataset, as_of)
        if args.site:
            write_site(decisions, args.output or ROOT / "site")
            created = "index.html"
        else:
            write_reports(decisions, args.output or ROOT / "output")
            created = "decisions.json, review.html, and summary.md"
    except DatasetError as error:
        print(f"Input rejected. {error}", file=sys.stderr)
        return 1
    except OSError:
        print("Could not write the reports. Check the output folder and permissions.", file=sys.stderr)
        return 1
    print(f"Processed {len(decisions)} messages. Created {created}. Emails sent: 0.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
