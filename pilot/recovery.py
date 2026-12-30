"""Section 8. Durable admission control for trusted, offline operations only.

The local operator owns the SQLite file. Use one connection per worker.
Callables must be side-effect free. A digest is evidence of a result, never
authority to send, charge, book, publish or replay an external write.
"""
from contextlib import closing, contextmanager
import hashlib
import json
import math
import re
import sqlite3
import time


class Transient(Exception):
    """A known safe-to-repeat local operation could not start."""


class RateLimited(Transient):
    """Capacity was refused before work started."""


class Uncertain(Exception):
    """Outcome unknown. Never permit automatic re-execution."""


def digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _scope(tenant, key):
    _require(all(type(v) is str and 0 < len(v) <= 200 and v == v.strip() for v in (tenant, key)),
             "Expected a trusted tenant and stable operation key")
    return digest([tenant, key])


def _amount(cents):
    _require(type(cents) is int and 0 <= cents <= 10**12, "Use nonnegative integer cents")
    return cents


def _result(state, attempts=0, due=0, output=None, replay=False):
    return dict(state=state, attempts=attempts, retry_at=due if state == "retry" else None,
                digest=output, replay=replay)


class Guard:
    """Reserve estimated cost per attempt. Policy and reduced capacity survive restarts."""
    LIMIT = 3
    LEASE = 120

    def __init__(self, db, *, budget_cents=0, workers=4, clock=time.time, sleep=time.sleep):
        _amount(budget_cents)
        _require(type(workers) is int and 1 <= workers <= 4, "Use one to four workers")
        self.db, self.clock, self.sleep = db, clock, sleep
        with self._lock():
            db.execute("""CREATE TABLE IF NOT EXISTS recovery_pool(
                id INTEGER PRIMARY KEY CHECK(id=1), budget INTEGER, reserved INTEGER,
                workers INTEGER, capacity INTEGER, paused INTEGER)""")
            db.execute("INSERT OR IGNORE INTO recovery_pool VALUES(1,?,0,?,?,0)",
                       (budget_cents, workers, workers))
            config = db.execute("SELECT budget,workers FROM recovery_pool").fetchone()
            _require(tuple(config) == (budget_cents, workers), "Existing policy differs. Review required")
            db.execute("""CREATE TABLE IF NOT EXISTS recovery_jobs(
                scope TEXT PRIMARY KEY, spec TEXT, state TEXT, attempts INTEGER,
                due REAL, output TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS recovery_log(
                seq INTEGER PRIMARY KEY, scope TEXT, at REAL, event TEXT, evidence TEXT)""")
            self._expire()

    @contextmanager
    def _lock(self):
        _require(not self.db.in_transaction, "Use a dedicated connection")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield

    def _now(self):
        at = self.clock()
        _require(type(at) in (int, float) and math.isfinite(at) and at >= 0, "Invalid clock")
        return at

    def _log(self, scope, event, evidence=None):
        self.db.execute("INSERT INTO recovery_log(scope,at,event,evidence) VALUES(?,?,?,?)",
                        (scope, self._now(), event, evidence))

    def _expire(self):
        for scope, in self.db.execute("SELECT scope FROM recovery_jobs WHERE state='running' AND due<=?",
                                      (self._now(),)).fetchall():
            self.db.execute("UPDATE recovery_jobs SET state='hold',due=0 WHERE scope=?", (scope,))
            self._log(scope, "lost_worker")

    def history(self, tenant, key):
        return [dict(seq=i, at=at, event=event, evidence=ref) for i, at, event, ref in self.db.execute(
            "SELECT seq,at,event,evidence FROM recovery_log WHERE scope=? ORDER BY seq", (_scope(tenant, key),))]

    def status(self):
        with self._lock():
            self._expire()
            budget, reserved, cap, paused = self.db.execute(
                "SELECT budget,reserved,capacity,paused FROM recovery_pool").fetchone()
            counts = dict(self.db.execute("SELECT state,count(*) FROM recovery_jobs GROUP BY state"))
            return dict(budget_cents=budget, reserved_cents=reserved, capacity=cap, paused=bool(paused),
                        states=counts)

    def run(self, tenant, key, inputs, operation, *, cost_cents=0, kind="local"):
        """One step. Only explicit pre-execution failures of local work can retry."""
        return self._step(tenant, key, inputs, operation, cost_cents, kind, None)

    def _step(self, tenant, key, inputs, operation, cost_cents, kind, _review):
        _require(callable(operation) and kind in ("local", "payment"), "Unsupported operation")
        scope = _scope(tenant, key)
        spec = digest([scope, kind, inputs, _amount(cost_cents)])
        with self._lock():
            self._expire()
            now = self._now()
            row = self.db.execute("SELECT spec,state,attempts,due,output FROM recovery_jobs WHERE scope=?",
                                  (scope,)).fetchone()
            if _review is not None:
                _require(kind == "local" and row and row[1] == "dead", "Only dead local work can be retested")
                _require(not self.db.execute("SELECT 1 FROM recovery_log WHERE scope=? AND evidence=?",
                                             (scope, digest(_review[1]))).fetchone(), "Review already consumed")
            attempts = 0
            if row:
                old, state, attempts, due, output = row
                _require(old == spec, "Idempotency key conflict. Reconcile the original request")
                if kind == "payment" and state == "done":
                    # Never serve a cached result that may since have been disputed.
                    self.db.execute("UPDATE recovery_jobs SET state='hold',output=NULL WHERE scope=?", (scope,))
                    self._log(scope, "reconcile_payment")
                    return _result("hold", attempts, replay=True)
                if _review is None and (state != "retry" or due > now):
                    return _result("busy" if state == "running" else state, attempts, due, output, True)
            budget, reserved, cap, paused = self.db.execute(
                "SELECT budget,reserved,capacity,paused FROM recovery_pool").fetchone()
            if paused:
                return _result("paused", attempts)
            if self.db.execute("SELECT count(*) FROM recovery_jobs WHERE state='running'").fetchone()[0] >= cap:
                return _result("busy", attempts)
            if cost_cents + reserved > budget:
                self.db.execute("UPDATE recovery_pool SET paused=1")
                self._log(scope, "budget_hold", spec)
                return _result("paused", attempts)
            self.db.execute("UPDATE recovery_pool SET reserved=reserved+?", (cost_cents,))
            attempts += 1
            self.db.execute("INSERT OR REPLACE INTO recovery_jobs VALUES(?,?,'running',?,?,NULL)",
                            (scope, spec, attempts, now + self.LEASE))
            if _review:
                self._log(scope, "cause_" + _review[0], digest(_review[1]))
                self._log(scope, "retest", _review[2])
            else:
                self._log(scope, "claimed", spec)

        # Never hold the SQLite writer lock while a worker runs.
        output, due, throttled = None, 0, False
        try:
            value = operation()
            if kind == "payment" and not (
                    type(value) is dict and set(value) == {
                        "status", "reason", "use", "payment_verified", "deployment_enabled",
                        "external_actions", "collected_cents"}
                    and value["use"] == "internal_only"
                    and (value["status"], value["reason"]) in (
                        ("sandbox_match", "review_only"), ("replay", "already_reviewed"))
                    and value.get("payment_verified") is False and value.get("deployment_enabled") is False
                    and value.get("external_actions") == [] and type(value.get("collected_cents")) is int
                    and value["collected_cents"] == 0):
                raise Uncertain()
            fingerprint = digest(value)
            if _review and fingerprint != _review[2]:
                state, event = "dead", "retest_mismatch"
            else:
                output, state, event = fingerprint, "done", "repaired" if _review else "completed"
        except Exception as exc:
            throttled = isinstance(exc, RateLimited)
            if kind == "payment":
                state, event = "hold", "reconcile_payment"
            elif isinstance(exc, (Uncertain, TimeoutError)):
                state, event = "hold", "unknown_outcome"
            elif isinstance(exc, Transient):
                event = "rate_limit" if throttled else "transient"
                state = "retry" if attempts < self.LIMIT and not _review else "dead"
                if state == "retry":
                    due = self._now() + 2 ** (attempts - 1)
            else:
                state, event = "dead", "operation_failed"

        with self._lock():
            self._expire()
            if throttled:
                self.db.execute("UPDATE recovery_pool SET capacity=max(1,capacity/2)")
                if event != "rate_limit":
                    self._log(scope, "rate_limit")
            changed = self.db.execute("""UPDATE recovery_jobs SET state=?,due=?,output=?
                WHERE scope=? AND state='running' AND attempts=? AND spec=?""",
                                      (state, due, output, scope, attempts, spec)).rowcount
            if changed != 1:
                return _result("hold", attempts)
            self._log(scope, event, output)
            if state == "dead":
                self._log(scope, "dead_letter")
            return _result(state, attempts, due, output)

    def complete(self, *args, **kwargs):
        """Wait through bounded retries outside the lock. Return holds to the operator."""
        for step in range(self.LIMIT):
            result = self.run(*args, **kwargs)
            if result["state"] != "retry" or step + 1 == self.LIMIT:
                break
            # A wall clock reset must not translate into an unbounded sleep.
            self.sleep(min(2, max(0, result["retry_at"] - self._now())))
        return result

    def repair(self, tenant, key, inputs, probe, *, cause, review, expected_digest, cost_cents=0):
        """One offline retest against an independently reviewed oracle. Never retry a hold."""
        _require(cause in ("input", "configuration", "throttling", "dependency", "implementation")
                 and type(review) is str and re.fullmatch(r"review-[a-z0-9-]{4,40}", review)
                 and type(expected_digest) is str and re.fullmatch(r"[a-f0-9]{64}", expected_digest),
                 "Supply a root cause, review reference and expected digest")
        proof = [cause, review, expected_digest]
        return self._step(tenant, key, inputs, probe, cost_cents, "local", proof)


def rehearse():
    """Real control-flow checks with a synthetic clock, no network or financial operation."""
    ticks, delays = [100], []

    def wait(seconds):
        ticks[0] += seconds
        delays.append(seconds)

    def limited():
        raise RateLimited()

    checks = {}
    with closing(sqlite3.connect(":memory:")) as db:
        g = Guard(db, clock=lambda: ticks[0], sleep=wait)
        r = g.complete("sample", "throttle", {}, limited)
        checks["backoff"] = delays == [1, 2] and g.status()["capacity"] == 1
        checks["dead_letter"] = r["state"] == "dead" and r["attempts"] == 3
        repaired = g.repair("sample", "throttle", {}, lambda: "ok", cause="throttling",
                            review="review-sample", expected_digest=digest("ok"))
        checks["verified_repair"] = repaired["state"] == "done" and repaired["digest"] == digest("ok")
        replay = g.run("sample", "throttle", {}, limited)
        checks["idempotency"] = replay["replay"] and replay["digest"] == repaired["digest"]
        other = g.run("other", "throttle", {}, lambda: "other")
        checks["tenant_scope"] = not other["replay"] and other["digest"] == digest("other")
        held = g.complete("sample", "ambiguous", {}, limited, kind="payment")
        checks["payment_hold"] = held["state"] == "hold" and held["attempts"] == 1
        paused = g.run("sample", "budget", {}, limited, cost_cents=1)
        checks["budget_stop"] = paused["state"] == "paused" and g.status()["reserved_cents"] == 0
    return dict(passed=all(checks.values()), checks=checks, external_actions=[])
