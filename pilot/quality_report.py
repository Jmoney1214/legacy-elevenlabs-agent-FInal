"""Offline, share-safe view of the fixed fictional evaluation pack. No customer file input."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import monitoring
import reliability


def render():
    report = reliability.run()
    if not report.get("passed"):
        raise ValueError("Hold. Use reliability.py for the failed case list or incomplete job IDs")
    checked = reliability.score(report["evidence"])
    if any(report.get(k) != v for k, v in checked.items()):
        raise ValueError("Evidence mismatch")
    data = dict(run=report, baseline=reliability.baseline(), example=monitoring.example(),
                day=datetime.now(ZoneInfo("America/New_York")).date().isoformat())
    page = Path(__file__).with_suffix(".template").read_text(encoding="utf-8")
    return page.replace("__EVIDENCE__", json.dumps(data, allow_nan=False).replace("<", r"\u003c"))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    target = parser.parse_args().output
    try:
        body = render()
        with target.open("x", encoding="utf-8") as file:
            file.write(body)
    except (OSError, ValueError) as error:
        sys.exit(str(error))
