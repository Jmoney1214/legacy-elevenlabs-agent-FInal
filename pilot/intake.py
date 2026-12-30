"""Generate a standalone local profile editor. Only supply the bundled fixtures."""
import argparse
import json
import os
from pathlib import Path

import factory
import knowledge
import receptionist as rx


def page():
    data = {
        "examples": [rx.load_profile(k) for k in ("hvac", "electrical", "plumbing", "roofing")],
        "unsafe": rx.UNSAFE_FACT.pattern,
        "intake": factory.INTAKE.pattern,
        "sensitive": "|".join([rx.SENSITIVE.pattern, factory.RESTRICTED.pattern, knowledge._UNTRUSTED.pattern]),
    }
    template = Path(__file__).with_suffix(".template").read_text(encoding="utf-8")
    return template.replace("__INTAKE__", json.dumps(data).replace("<", r"\u003c"))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output
    with output.open("x", encoding="utf-8") as destination:
        destination.write(page())
