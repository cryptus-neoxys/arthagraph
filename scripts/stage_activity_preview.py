"""Stage archived Phase 2 data for local review, never for public release."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

from adapters.dgca_aviation import parse_monthly_csv
from adapters.ppac_fuel import SOURCE_URL, parse_ppac


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="source", required=True)
    ppac = subparsers.add_parser("ppac")
    ppac.add_argument("report", type=Path)
    ppac.add_argument("--fiscal-start-year", required=True, type=int)
    dgca = subparsers.add_parser("dgca")
    dgca.add_argument("report", type=Path)
    dgca.add_argument("--month", required=True, help="Reporting month (YYYY-MM)")
    dgca.add_argument("--source-url", required=True, help="Official originating report URL")
    args = parser.parse_args()

    try:
        raw = args.report.read_bytes()
        if args.source == "ppac":
            facts = parse_ppac(raw, fiscal_start_year=args.fiscal_start_year)
            rows = [
                {
                    "month": fact.month,
                    "metric_id": fact.metric_id,
                    "unit": fact.unit,
                    "value": fact.value,
                    "source_url": SOURCE_URL,
                }
                for fact in facts
            ]
        else:
            url = urlsplit(args.source_url)
            host = url.hostname or ""
            if (
                url.scheme != "https"
                or url.username is not None
                or url.password is not None
                or not (
                    host == "dgca.gov.in"
                    or host.endswith(".dgca.gov.in")
                    or host == "public-prd-dgca.s3.ap-south-1.amazonaws.com"
                )
            ):
                raise ValueError("expected an official DGCA HTTPS report URL")
            rows = [
                {
                    "month": fact.period_month,
                    "metric_id": fact.metric_id,
                    "unit": fact.unit,
                    "value": int(fact.value) if fact.unit == "passengers" else float(fact.value),
                    "source_url": args.source_url,
                }
                for fact in parse_monthly_csv(raw, period_month=args.month)
            ]
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(json.dumps(rows, allow_nan=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
