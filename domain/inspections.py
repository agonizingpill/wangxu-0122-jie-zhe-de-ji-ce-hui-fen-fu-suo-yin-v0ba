"""实勘记录 · 界折 · 地籍测绘分幅索引。

A field inspection records what a completed check of an old task found: either
the boundary verified in place (无误) or field rework was required (返工).  Each
record carries the approved change that authorised the check, plus the task's
region, scale and boundary vertex count frozen at recording time, so later
roster edits cannot silently rewrite past evidence.
"""
from domain.contract import require_text, require_int
from domain import changes as changes_module, fieldwork
from runtime.errors import BusinessError

OUTCOMES = ("verified", "rework")
ALIASES = {"verified": "verified", "无误": "verified", "rework": "rework", "返工": "rework"}


def _outcome(body):
    value = require_text(body, "outcome", limit=20)
    outcome = ALIASES.get(value, value)
    if outcome not in OUTCOMES:
        raise BusinessError("outcome expects verified or rework", 400, code="invalid_field")
    return outcome


def derive(conn, task, change, outcome):
    shape = fieldwork.task_shape(conn, task)
    source = fieldwork.change_shape(conn, change)
    if source["survey"]["ref"] != shape["survey"]["ref"]:
        raise BusinessError("Field evidence must cite the task's own approved change", code="foreign_change")
    if source["parcel"]["ref"] != shape["parcel"]["ref"]:
        raise BusinessError("Field evidence must cite the task's own approved change", code="foreign_change")
    return {
        "task": shape["survey"]["ref"],
        "task_revision": shape["survey"]["revision"],
        "change_ref": source["change"]["ref"],
        "change_revision": source["change"]["revision"],
        "region": shape["region"],
        "scale": shape["scale"],
        "vertices": shape["vertices"],
        "outcome": outcome,
    }


def current(conn, reference):
    return conn.execute(
        "SELECT * FROM inspections_current WHERE ref=?",
        (reference,),
    ).fetchone()


def read_live(conn, reference):
    row = current(conn, reference)
    if row is None or row["withdrawn"]:
        return None
    if fieldwork_stale(conn, row):
        return None
    return dict(row)


def fieldwork_stale(conn, row):
    if changes_module.read_live(conn, row["change_ref"]) is None:
        return True
    try:
        shape = fieldwork.task_shape(conn, row["task"])
    except BusinessError:
        return True
    return shape["survey"]["revision"] != row["task_revision"]


def _field(body, *names, limit=80):
    for name in names:
        if name in body:
            return require_text(body, name, limit=limit)
    raise BusinessError(f"{names[0]} expects text of at most {limit} characters", 400, code="invalid_field")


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
    task = _field(body, "task", "survey")
    change = _field(body, "change", "change_ref", "change_key")
    outcome = _outcome(body)
    record = derive(conn, task, change, outcome)
    save(conn, reference, observed + 1, 0, source, observed or None, record)
    return dict(current(conn, reference))


def save(conn, reference, revision, withdrawn, source, prior, record):
    conn.execute(
        "INSERT INTO inspections_revisions (ref, revision, withdrawn, source, prior, task, task_revision, change_ref, change_revision, region, scale, vertices, outcome) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (reference, revision, withdrawn, source, prior, *(record[k] for k in (
            'task',
            'task_revision',
            'change_ref',
            'change_revision',
            'region',
            'scale',
            'vertices',
            'outcome',
        ))),
    )


def inspect(conn, body, role):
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
        "SELECT * FROM inspections_revisions WHERE ref=? AND revision<? ORDER BY revision DESC LIMIT ?",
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
        "SELECT ref FROM inspections_current WHERE ref>? AND withdrawn=0 ORDER BY ref",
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


def evidence(conn, scale, region, vertices):
    """Live evidence counts for one scale, canonical region and vertex tier."""
    verified = rework = 0
    rows = conn.execute(
        """SELECT ref FROM inspections_revisions
        WHERE withdrawn=0 AND scale=? AND region=? AND vertices=?""",
        (scale, region, vertices),
    )
    for row in rows:
        live = read_live(conn, row["ref"])
        if live is None:
            continue
        if live["outcome"] == "verified":
            verified += 1
        else:
            rework += 1
    return verified, rework
