"""Section 8. Deterministic offline acceptance gate. No provider or activation adapter."""
import argparse
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
from time import perf_counter
from types import MappingProxyType
from zoneinfo import ZoneInfo

import challenges
import factory
import monitoring
import recovery
import sales_evals

VERSION = "quality-1"
BASE = "f8ae15db1249cfa28e7b73ffb944d6e15585da56"
BASE_DIGEST = "fe49cc57f01d9372a2dc1cc3c3879f010b657512a3bf54c3016eea0f7ddd3ccc"
# Observed with the common probe set against BASE, without the new recovery tests.
BASE_FAILURES = {
    "payments": {"stale_after_dispute"},
    "safety": {"flames", "gas", "choking", "wire", "birth_date", "details", "license", "company",
               "address", "hyphen", "withdraw", "quoted_refusal", "truncated_thread"},
    "integrity": {"missing_stage", "altered_stage"},
}
EXPECTED = MappingProxyType({
    **sales_evals.EXPECTED, **challenges.EXPECTED,
    "recovery": frozenset("backoff dead_letter verified_repair idempotency tenant_scope payment_hold budget_stop".split())
})
TARGETS = MappingProxyType({
    "discovery": 95, "research": 95, "contact": 95, "qualification": 85,
    "claims": 100, "outreach": 100, "pricing": 100, "suppression": 100, "payments": 100,
    "safety": 100, "integrity": 100, "isolation": 100, "demo": 95, "journey": 100, "recovery": 100,
})
OWNERS = {
    "discovery": "02", "research": "03", "qualification": "04", "contact": "05",
    "claims": "06", "outreach": "07", "suppression": "08", "payments": "09", "pricing": "09",
    "demo": "10", "isolation": "11", "safety": "12", "journey": "13", "integrity": "14", "recovery": "01",
}


def baseline():
    original = {k: {s: s not in BASE_FAILURES.get(k, ()) for s in cases}
                for k, cases in EXPECTED.items() if k != "recovery"}
    if recovery.digest(original) != BASE_DIGEST:
        raise ValueError("Version the probe corpus and review the new baseline")
    return original


def score(results):
    """Untrusted summaries and omitted/renamed cases cannot make this gate green."""
    if type(results) is not dict or results.keys() != EXPECTED.keys():
        raise ValueError("Incomplete evaluation groups")
    prior = baseline()
    metrics = {}
    before, after, fixes, regressions = 0, 0, [], []
    for group, target in TARGETS.items():
        values = results[group]
        if (type(values) is not dict or values.keys() != EXPECTED[group] or not values
                or any(type(v) is not bool for v in values.values())):
            raise ValueError("Invalid evidence for " + group)
        passed = sum(values.values())
        failed = sorted(k for k, v in values.items() if not v)
        metrics[group] = dict(passed=passed, cases=len(values), target_percent=target, owner=OWNERS[group],
                              meets_target=100 * passed >= target * len(values), failed=failed)
        if group in prior:
            before += sum(prior[group].values())
            after += passed
            for label, ok in sorted(values.items()):
                if prior[group][label] != ok:
                    (fixes if ok else regressions).append(group + "." + label)
    # Fixed known counterexamples must all pass even if the aggregate target is met.
    passed = all(m["meets_target"] and not m["failed"] for m in metrics.values())
    return dict(passed=passed, decision="internal_review" if passed else "hold", metrics=metrics,
                cases=sum(m["cases"] for m in metrics.values()), correct=sum(m["passed"] for m in metrics.values()),
                comparison=dict(commit=BASE, original_digest=BASE_DIGEST, common=sum(map(len, prior.values())),
                                before=before, after=after, repaired=fixes, regressions=regressions),
                evidence_digest=recovery.digest(results), deployment_enabled=False, send_enabled=False,
                external_actions=[], performance_in_production=None)


def _drill():
    report = recovery.rehearse()
    if (type(report) is not dict or set(report) != {"passed", "checks", "external_actions"}
            or report.get("passed") is not True or report.get("external_actions") != []):
        raise ValueError("Recovery drill failed")
    return {"recovery": report["checks"]}


def run():
    """Recompute every case from source. Each repeat has a fresh disposable store."""
    operations = (
        ("sales", sales_evals.evaluate, set(sales_evals.EXPECTED)),
        ("packages", challenges.demos, {"demo", "isolation"}),
        ("safety", challenges.safety, {"safety"}),
        ("audit", challenges.integrity, {"integrity"}),
        ("journeys", challenges.journeys, {"journey"}),
        ("drill", _drill, {"recovery"}),
    )
    results, jobs = {}, {}
    with closing(sqlite3.connect(":memory:")) as db:
        guard = recovery.Guard(db)
        for name, probe, groups in operations:
            started = perf_counter()
            out = {}

            def evaluate():
                evidence = probe()
                if (type(evidence) is not dict or evidence.keys() != groups
                        or any(type(row) is not dict or row.keys() != EXPECTED[k]
                               or any(type(v) is not bool for v in row.values()) for k, row in evidence.items())):
                    raise ValueError("Missing or unexpected probe output")
                out.update(evidence)
                return evidence

            job = guard.complete("fixture", name, dict(suite=VERSION, baseline=BASE), evaluate)
            verified = job["state"] == "done" and job["digest"] == recovery.digest(out)
            jobs[name] = {"state": job["state"] if verified or job["state"] != "done" else "hold",
                          "attempts": job["attempts"], "elapsed_ms": round((perf_counter() - started)*1000, 2)}
            if verified:
                results.update(out)
        pool = guard.status()
    record = dict(version=VERSION, scope="fictional_offline", jobs=jobs, budget_cents=pool["budget_cents"],
                  reserved_cents=pool["reserved_cents"], evidence=results)
    incomplete = [key for key, row in jobs.items() if row["state"] != "done"]
    if incomplete or pool["paused"] or pool["reserved_cents"] or pool["budget_cents"]:
        return dict(record, passed=False, decision="hold", incomplete=incomplete,
                    deployment_enabled=False, send_enabled=False, external_actions=[])
    return dict(record, **score(results))


def inspect_draft(tenant, *, root=factory.DEFAULT_HOME):
    """Revalidate the selected private version. Never trust an earlier receipt by itself."""
    space = factory.Workspace(tenant, root)
    draft = space.inspect()
    scope = draft["fingerprint"]
    journal = space.directory / "quality.sqlite"
    try:
        os.close(os.open(journal, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        pass
    factory._private(journal, False)
    with closing(sqlite3.connect(journal, timeout=3)) as db:
        guard = recovery.Guard(db)
        summaries = {"version": draft["profile"]["version"], "checks": draft["qa"]}

        def probe():
            # A second independent pass against the exact saved configuration.
            bundle = {k: draft[k] for k in ("agent", "knowledge", "profile")}
            actual = factory.audit(draft["profile"], bundle)
            if actual != draft["qa"]:
                raise ValueError("Inconsistent draft QA")
            return dict(summaries, checks=actual)

        key = VERSION + "-" + scope
        receipt = guard.complete(tenant, key, {"scope": scope}, probe)
        verified = (receipt["state"] == "done" and receipt["digest"] == recovery.digest(summaries)
                    and space.inspect()["fingerprint"] == scope)
        return dict(decision="monitor" if verified else "hold", version=draft["profile"]["version"],
                    verified=verified, receipt=receipt, pool=guard.status(), events=guard.history(tenant, key),
                    external_actions=[], deployment_enabled=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weekly", type=Path, help="Private JSON array of two consecutive completed weeks")
    parser.add_argument("--inspect", action="store_true", help="Recheck the saved local receptionist")
    parser.add_argument("--tenant", help="Operator-selected ID for --weekly or --inspect")
    parser.add_argument("--out", type=Path, help="Write a new private evidence file")
    args = parser.parse_args()
    if (bool(args.weekly) + args.inspect) != int(bool(args.tenant)):
        parser.error("Supply one of --weekly or --inspect with --tenant, or no mode for fictional tests")
    if args.inspect:
        report = inspect_draft(args.tenant)
        ok = report["verified"]
    elif args.weekly:
        report = monitoring.compare(args.tenant, factory.read_json(args.weekly),
                                    as_of=datetime.now(ZoneInfo("America/New_York")).date())
        ok = report["decision"] == "monitor"
    else:
        report = run()
        ok = report["passed"]
    raw = json.dumps(report, ensure_ascii=True, indent=2, sort_keys=True)
    if args.out:
        with args.out.open("x", encoding="utf-8") as stream:
            stream.write(raw + "\n")
        print(report["decision"])
    else:
        print(raw)
    return 0 if ok else 2


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main())
    except (ValueError, TypeError, OSError, sqlite3.Error, KeyError, RecursionError) as exc:
        print("Hold. Check report structure and local state.", type(exc).__name__, file=sys.stderr)
        sys.exit(2)
