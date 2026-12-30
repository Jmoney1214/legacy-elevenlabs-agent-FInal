"""Generate a read-only, local qualification board. No outbound controls or analytics."""
import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from oversight import require


def render(report, order):
    safe = []
    rank = {name:i for i,name in enumerate(order)}
    for row in report["rows"]:
        require(row["send_allowed"] is False and row["external_actions"] == [], "outbound flag")
        for link in (row["source"],*row["extra_sources"]):
            u = urlsplit(link)
            require(u.scheme == "https" and u.hostname and not u.username and not u.password, "invalid source")
        d = {k:row[k] for k in ("name","trade","service","city","source","extra_sources","note","action",
                                  "points","score","grade","unknown","coverage","holds","email_verified")}
        if row["action"] in ("copy_review","demo_review"):
            d["question"] = order[row["name"]]
        safe.append(d)
    safe.sort(key=lambda r:(rank.get(r["name"],len(rank)), -r["score"], r["name"]))
    result = dict(day=report["day"], rows=safe, journal=report["journal"])
    return Path(__file__).with_name("shortlist.template").read_text().replace(
        "__DATA__",json.dumps(result).replace("<",r"\u003c"))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    for arg in ("report","questions","output"):
        parser.add_argument(arg,type=Path)
    args = parser.parse_args()
    html = render(json.loads(args.report.read_text()),json.loads(args.questions.read_text()))
    with args.output.open("x",encoding="utf8") as f:
        f.write(html)
