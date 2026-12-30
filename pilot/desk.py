"""Render a private, static review from a checked connector snapshot."""
import argparse
import json
from pathlib import Path


def page(payload):
    return Path(__file__).with_name("desk.template").read_text().replace(
        "__PAYLOAD__",json.dumps(payload).replace("<",r"\u003c"))


def render(folder):
    """Preserve the historical Python entry point while requiring current snapshots."""
    from datetime import datetime, timezone
    from contextlib import closing
    import sqlite3
    from integration import build
    path = (folder/"sales2.sqlite").resolve(strict=True).as_uri()+"?mode=ro"
    with closing(sqlite3.connect(path,uri=True)) as db:
        db.execute("BEGIN")
        return page(build(folder,db,datetime.now(timezone.utc)))


if __name__ == "__main__":
    import os
    from integration import run
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    parser.add_argument("output",type=Path)
    print(json.dumps(run(**vars(parser.parse_args()))))
