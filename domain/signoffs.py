"""复测意见 · 界折 · 地籍测绘分幅索引。

A sign-off answers one question for a pending task: may it skip the field
re-check (免测), or must it be re-surveyed (复测)?  The opinion is not a
judgement about the task in isolation.  It is the station's calibrated rule
applied to completed field evidence for the same scale, the same canonical work
area and the same boundary vertex tier.

The rule is a majority vote over live evidence:

* most records verified in place -> 免测
* most records needed field rework, or a tie -> 复测

Under-dispatching is treated as the worse error: a tie keeps the re-survey.
Each sign-off stores, frozen at signing time, the opinion and the two
misjudgment counts that the rule would have produced against the evidence then
on file.  Later evidence therefore never rewrites what a signed opinion said.
"""
from hashlib import blake2b

from domain.contract import require_text, require_int
from domain import fieldwork, inspections
from runtime.errors import BusinessError

EXEMPT = "免测"
RESURVEY = "复测"
MAX_MISSED_REWORK = 2
MAX_WASTED_TRIPS = 3


def opinion_for(verified, rework):
    if verified + rework == 0:
        raise BusinessError("No completed field evidence for this task tier", code="no_evidence")
    return RESURVEY if rework >= verified else EXEMPT


def misjudgments(opinion, verified, rework):
    """How the rule would have miscalled the evidence it was calibrated on."""
    if opinion == EXEMPT:
        return (rework, 0)
    return (0, verified)


def digest(verified, rework, evidence_count, opinion, missed, wasted):
    value = f"{verified}:{rework}:{evidence_count}:{opinion}:{missed}:{wasted}"
    return blake2b(value.encode(), digest_size=32).hexdigest()


def derive(conn, task):
    shape = fieldwork.task_shape(conn, task)
    verified, rework = inspections.evidence(conn, shape["scale"], shape["region"], shape["vertices"])
    opinion = opinion_for(verified, rework)
    missed, wasted = misjudgments(opinion, verified, rework)
    return {
        "task": shape["survey"]["ref"],
        "task_revision": shape["survey"]["revision"],
        "region": shape["region"],
        "scale": shape["scale"],
        "vertices": shape["vertices"],
        "opinion": opinion,
        "verified": verified,
        "rework": rework,
        "evidence_count": verified + rework,
        "missed_rework": missed,
        "wasted_trips": wasted,
        "evidence_digest": digest(verified, rework, verified + rework, opinion, missed, wasted),
    }


def current(conn, reference):
    return conn.execute(
        "SELECT * FROM signoffs_current WHERE ref=?",
        (reference,),
    ).fetchone()


def read_live(conn, reference):
    row = current(conn, reference)
    if row is None or row["withdrawn"]:
        return None
    # A sign-off stays readable after later evidence arrives: only its own task
    # revision can invalidate it.
    live = conn.execute(
        "SELECT revision FROM surveys_current WHERE ref=? AND withdrawn=0",
        (row["task"],),
    ).fetchone()
    if live is None or live["revision"] != row["task_revision"]:
        return None
    return dict(row)


def apply(conn, body, role):
    reference = require_text(body, "ref", limit=80)
    expect = require_int(body, "expected_revision", 0, 1000000000, default=0)
    source = require_text(body, "source", limit=80, default=role)
    old = current(conn, reference)
    observed = old["revision"] if old else 0
    if expect != observed:
        raise BusinessError("Revision changed since last inspection", code="stale_revision")
    if old and old["withdrawn"]:
        raise BusinessError("Withdrawn references are closed", code="withdrawn")
    task = require_text(body, "task", limit=80)
    record = derive(conn, task)
    save(conn, reference, observed + 1, 0, source, observed or None, record)
    return dict(current(conn, reference))


def save(conn, reference, revision, withdrawn, source, prior, record):
    conn.execute(
        "INSERT INTO signoffs_revisions (ref, revision, withdrawn, source, prior, task, task_revision, region, scale, vertices, opinion, verified, rework, missed_rework, wasted_trips, evidence_count, evidence_digest) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (reference, revision, withdrawn, source, prior, *(record[k] for k in (
            'task',
            'task_revision',
            'region',
            'scale',
            'vertices',
            'opinion',
            'verified',
            'rework',
            'missed_rework',
            'wasted_trips',
            'evidence_count',
            'evidence_digest',
        ))),
    )


def latest_for_task(conn, task):
    row = conn.execute(
        "SELECT ref FROM signoffs_current WHERE task=? ORDER BY revision DESC, ref LIMIT 1",
        (task,),
    ).fetchone()
    if row is None:
        return None
    return read_live(conn, row["ref"])


def inspect(conn, body, role):
    if "task" in body and "ref" not in body:
        task = require_text(body, "task", limit=80)
        active = latest_for_task(conn, task)
        if active is None:
            raise BusinessError("Task has no signed opinion", 404, code="not_found")
        return {**active, "status": "current"}
    reference = require_text(body, "ref", limit=80)
    row = current(conn, reference)
    if row is None:
        raise BusinessError("Reference does not exist", 404, code="not_found")
    active = read_live(conn, reference)
    if active is None and role == "viewer":
        return {"ref": reference, "revision": row["revision"], "status": "unavailable"}
    return {**dict(row), "status": "current" if active is not None else "unavailable"}


def history(conn, body, role):
    reference = require_text(body, "ref", limit=80)
    prior_to = require_int(body, "before_revision", 1, 1000000001, default=1000000001)
    maximum = require_int(body, "limit", 1, 100, default=25)
    rows = conn.execute(
        "SELECT * FROM signoffs_revisions WHERE ref=? AND revision<? ORDER BY revision DESC LIMIT ?",
        (reference, prior_to, maximum),
    ).fetchall()
    if not rows and current(conn, reference) is None:
        raise BusinessError("Reference does not exist", 404, code="not_found")
    return {"ref": reference, "revisions": [dict(row) for row in rows]}


def withdraw(conn, body, role):
    reference = require_text(body, "ref", limit=80)
    expect = require_int(body, "expected_revision", 1, 1000000000)
    reason = require_text(body, "reason", limit=80)
    old = current(conn, reference)
    if old is None:
        raise BusinessError("Reference does not exist", 404, code="not_found")
    if old["revision"] != expect:
        raise BusinessError("Revision changed since last inspection", code="stale_revision")
    if old["withdrawn"]:
        return {"ref": reference, "revision": expect, "status": "withdrawn"}
    save(conn, reference, expect + 1, 1, reason, expect, old)
    return {"ref": reference, "revision": expect + 1, "status": "withdrawn"}


def available(conn, body, role):
    cursor = require_text(body, "after", limit=80, default="", allow_empty=True)
    maximum = require_int(body, "limit", 1, 100, default=25)
    candidates = conn.execute(
        "SELECT ref FROM signoffs_current WHERE ref>? AND withdrawn=0 ORDER BY ref",
        (cursor,),
    )
    entries = []
    for candidate in candidates:
        row = read_live(conn, candidate["ref"])
        if row is not None:
            entries.append(row)
            if len(entries) >= maximum:
                break
    return {"entries": entries, "after": entries[-1]["ref"] if len(entries) == maximum else None}


def roster(conn, body, role):
    """Pending tasks with their signed opinion, grouped for the station desk."""
    cursor = require_text(body, "after", limit=80, default="", allow_empty=True)
    maximum = require_int(body, "limit", 1, 100, default=50)
    rows = conn.execute(
        "SELECT ref, region, scale, score FROM surveys_current WHERE ref>? AND withdrawn=0 ORDER BY ref",
        (cursor,),
    )
    entries = []
    totals = {EXEMPT: 0, RESURVEY: 0}
    calibration = {}
    for row in rows:
        if not row["ref"].startswith("task-"):
            continue
        try:
            shape = fieldwork.task_shape(conn, row["ref"])
        except BusinessError:
            continue
        signed = latest_for_task(conn, row["ref"])
        entry = {
            "task": row["ref"],
            "region": shape["region"],
            "scale": shape["scale"],
            "vertices": shape["vertices"],
            "score": row["score"],
            "exempt_from_field_check": row["score"] >= 90,
            "opinion": signed["opinion"] if signed else None,
            "missed_rework": signed["missed_rework"] if signed else None,
            "wasted_trips": signed["wasted_trips"] if signed else None,
        }
        if signed:
            totals[signed["opinion"]] += 1
            # Every task in one evidence tier shares the same calibration; count
            # each distinct evidence snapshot once rather than once per task.
            calibration.setdefault(signed["evidence_digest"], signed)
        entries.append(entry)
        if len(entries) >= maximum:
            break
    missed = sum(item["missed_rework"] for item in calibration.values())
    wasted = sum(item["wasted_trips"] for item in calibration.values())
    return {
        "entries": entries,
        "after": entries[-1]["task"] if len(entries) == maximum else None,
        "totals": {
            "signed": totals[EXEMPT] + totals[RESURVEY],
            EXEMPT: totals[EXEMPT],
            RESURVEY: totals[RESURVEY],
            "tiers": len(calibration),
            "missed_rework": missed,
            "wasted_trips": wasted,
            "within_tolerance": missed <= MAX_MISSED_REWORK and wasted <= MAX_WASTED_TRIPS,
        },
    }
