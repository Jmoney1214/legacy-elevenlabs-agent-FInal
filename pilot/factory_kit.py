"""Produce a portable offline distribution from a fixed allowlist, without scanning the repo."""
import argparse
from hashlib import sha256
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import factory
import knowledge
import receptionist as rx


def guide(examples):
    """Text demo or guided import. Only a verified operator can supply real review evidence."""
    print("\nRiley   /   Private rehearsal\nNo network, calls, live booking or deployment.\n")
    for key, item in examples.items():
        print(f"  {key:<12} {item['business']}")
    print("  custom       Review a local profile.json")
    choice = input("\nChoose a business [hvac]  ").strip().lower() or "hvac"
    if choice == "custom":
        tenant = input("Enter the operator-assigned business ID  ").strip()
        location = input("Path to the profile [~/Downloads/profile.json]  ").strip() or "~/Downloads/profile.json"
        profile = factory.read_json(Path(location).expanduser())
    else:
        factory.require(choice in examples, "Choose a listed sample or custom")
        tenant, profile = choice, examples[choice]
    draft = factory.prepare(tenant, profile)
    agent = draft["agent"]
    print("\n" + agent["conversation_config"]["agent"]["first_message"])
    print(f"{factory.summary(draft)['checks']} local checks passed. Requested routing is disabled.")
    print("Try a question such as “" + next(iter(profile["faqs"])) + "”")
    print("Use fictional questions only. Press Return on an empty line to finish.")
    while True:
        question = input("\nYou   ").strip()
        if not question:
            break
        view = {k: draft[k] for k in ("agent", "profile", "knowledge")}
        print("Riley  " + knowledge.answer(view, question)["result"])
    if choice != "custom":
        print("Rehearsal ended. No files were saved.")
        return
    print("\nReview the generated configuration and public facts before saving.")
    print(json.dumps(draft, ensure_ascii=False, indent=2))
    space = factory.Workspace(tenant)
    history = space.history() if space.path.exists() else []
    prior = len(history)
    print(f"\nCurrent journal revision {prior}. Draft version {profile['version']}.")
    print("Saving requires independent business and owner reviews of this exact draft.")
    print("Use only opaque references such as review- followed by a record code. Never enter a name or key.")
    if input("Type the first 12 characters of the reviewed fingerprint to save, or Return to exit  ").strip() != draft["fingerprint"][:12]:
        print("Draft discarded. No files were saved.")
        return
    record = factory.review_record(draft)
    record["business_review"] = input("Business review reference  ").strip()
    record["owner_review"] = input("Owner review reference  ").strip()
    result = space.build(profile, record, expected=prior)
    print(f"Saved local draft at journal revision {result['revision']}. No deployment.")
    if input("Type export to make a private ZIP, or press Return  ").strip() == "export":
        print("Private ZIP", space.export(expected_fingerprint=draft["fingerprint"]))


HELP = """RILEY   /   Private receptionist kit

Open Terminal in the extracted folder on a Mac with Python 3.10 or newer.
Run the following command.

    python3 Riley.pyz

Press Return for a fictional cooling company. Ask about heat pumps, hours or a
transfer, then press Return on an empty line. The text demo makes no calls.

To review a business, fill out the separate offline intake page and download
profile.json. Choose custom in the program. Use the ID assigned by the operator
outside the form. Review the exact generated facts, agent, controls and fingerprint
with the business and the owner. Press Return to exit without saving until both
reviews are documented. Keep the same kit and file for the review and the build.

A review reference is an opaque code beginning with review- followed by 4 to 40
lowercase letters, numbers or hyphens. Use distinct references to actual records
kept separately. The program checks consistency. It cannot authenticate reviewers.
Keep public business facts only. No contact details, private data or secrets.

The operator's private folder is ~/.riley-drafts/<business-id>. Each version has
a profile, knowledge base, agent configuration and test evidence. Exports contain
readable JSON. Keep the directory and exports private. Use an encrypted device.
The examples here are fictional QA outputs. They confer no sign-off or payment.

For advanced controls run python3 Riley.pyz --help. Replace ID with the business ID.

    python3 Riley.pyz history ID
    python3 Riley.pyz inspect ID --version 1
    python3 Riley.pyz ask ID 'What are your hours?'
    python3 Riley.pyz export ID

For rollback, inspect the earlier version first. Use the latest history sequence
as REVISION, the earlier version as VERSION and its full fingerprint as DIGEST.
Replace REVIEW with a separate review reference for this rollback.

    python3 Riley.pyz rollback ID VERSION DIGEST --expected REVISION --approval REVIEW

Never use the files for live deployment. Real payment, approval, privacy review,
isolated provider setup, QA and explicit activation permission are still required.
"""


def distribution(destination):
    here = Path(__file__).resolve().parent
    samples = {key: rx.load_profile(key) for key in ("hvac", "plumbing", "electrical", "roofing")}
    executable = io.BytesIO()
    with ZipFile(executable, "w", compression=ZIP_DEFLATED) as app:
        for module in ("factory", "receptionist", "quality", "knowledge"):
            app.write(here / (module + ".py"), module + ".py")
        from inspect import getsource
        entry = """import sys, os, json, runpy, sqlite3
from pathlib import Path
if len(sys.argv) > 1:
    runpy.run_module("factory", run_name="__main__")
    sys.exit(0)
import factory, knowledge
os.umask(0o077)
"""
        entry += getsource(guide) + "\ntry:\n    guide(" + repr(samples) + ")\n"
        entry += """except (ValueError, OSError, KeyError, TypeError, sqlite3.Error, RecursionError) as exc:
    print("Operation held.", str(exc) if type(exc) is ValueError else type(exc).__name__)
    sys.exit(2)
except (EOFError, KeyboardInterrupt):
    print("Session closed.")
"""
        app.writestr("__main__.py", entry)
    files = {"Riley.pyz": executable.getvalue(), "Start here.txt": HELP.encode()}
    with TemporaryDirectory() as root:
        for key, profile in samples.items():
            draft = factory.prepare(key, profile)
            fixture = dict(factory.review_record(draft), business_review="review-synthetic-business",
                           owner_review="review-synthetic-owner")
            space = factory.Workspace(key, root)
            space.build(profile, fixture, expected=0)
            result = space.export()
            files["Fictional samples/" + result.name] = result.read_bytes()
    with destination.open("xb") as output, ZipFile(output, "w", compression=ZIP_DEFLATED) as kit:
        for path, data in files.items():
            kit.writestr(path, data)
        kit.writestr("SHA256SUMS", "".join(sha256(data).hexdigest() + "  " + path + "\n"
                                         for path, data in files.items()))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    distribution(parser.parse_args().output)
