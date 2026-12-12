"""Task shape lookup and the deterministic station scenario.

A pending task is one survey with one sheet and one parcel.  Field evidence and
sign-offs both need the task's canonical region, scale and boundary vertex
count, so this module keeps that lookup in one place.
"""
from domain import changes, parcels, regions, sheets, surveys
from runtime.errors import BusinessError


def task_shape(conn, reference):
    survey = surveys.read_live(conn, reference)
    if survey is None:
        raise BusinessError("Unavailable survey reference", code="stale_reference")
    found = []
    for sheet_row in conn.execute(
        "SELECT ref FROM sheets_current WHERE surveys_ref=? ORDER BY ref", (reference,)
    ):
        sheet = sheets.read_live(conn, sheet_row["ref"])
        if sheet is None:
            continue
        for parcel_row in conn.execute(
            "SELECT ref FROM parcels_current WHERE sheets_ref=? ORDER BY ref", (sheet["ref"],)
        ):
            parcel = parcels.read_live(conn, parcel_row["ref"])
            if parcel is not None:
                found.append((sheet, parcel))
    if not found:
        raise BusinessError("Task has no registered boundary", code="no_boundary")
    if len(found) > 1:
        raise BusinessError("Task has more than one registered boundary", code="ambiguous_boundary")
    sheet, parcel = found[0]
    return {
        "survey": survey,
        "sheet": sheet,
        "parcel": parcel,
        "region": regions.canonical(survey["region"]),
        "scale": survey["scale"],
        "vertices": parcel["vertices"],
    }


def change_shape(conn, reference):
    change = changes.read_live(conn, reference)
    if change is None:
        raise BusinessError("Unavailable changes reference", code="stale_reference")
    if not change["approved"]:
        raise BusinessError("Field evidence needs an approved boundary change", code="change_not_approved")
    parcel = parcels.read_live(conn, change["parcels_ref"])
    if parcel is None:
        raise BusinessError("Unavailable parcels reference", code="stale_reference")
    sheet = sheets.read_live(conn, parcel["sheets_ref"])
    if sheet is None:
        raise BusinessError("Unavailable sheets reference", code="stale_reference")
    survey = surveys.read_live(conn, sheet["surveys_ref"])
    if survey is None:
        raise BusinessError("Unavailable survey reference", code="stale_reference")
    return {"change": change, "parcel": parcel, "sheet": sheet, "survey": survey}


def _register(conn, reference, region, vertices, grid, source="operator"):
    surveys.apply(conn, {"ref": reference, "region": region, "scale": 5000, "source": source}, source)
    sheet_ref = f"sheet-{reference}"
    sheets.apply(conn, {
        "ref": sheet_ref, "grid": f"G{grid}", "survey_key": reference, "area": 240,
        "surveys": reference, "source": source,
    }, source)
    parcels.apply(conn, {
        "ref": f"parcel-{reference}", "parcel_no": f"P-{reference}", "sheet_key": sheet_ref,
        "vertices": vertices, "sheets": sheet_ref, "source": source,
    }, source)


def _evidence(conn, reference, outcome, grid, source="operator"):
    change_ref = f"change-{reference}"
    changes.apply(conn, {
        "ref": change_ref, "parcel_key": f"parcel-{reference}", "reason": "旧任务变更已批",
        "approved": True, "parcels": f"parcel-{reference}", "source": source,
    }, source)
    from domain import inspections
    inspections.apply(conn, {
        "ref": f"inspection-{reference}", "task": reference, "change": change_ref,
        "outcome": outcome, "source": source,
    }, source)


def install(conn):
    """Create the 13 approved field records and the 24 pending tasks."""
    grid = 100
    evidence = []
    legacy = [
        (4, ["verified"] * 4),
        (8, ["rework"] * 4),
        (6, ["verified", "verified", "verified", "rework", "rework"]),
    ]
    spellings = ["柳湾", "柳湾测绘作业区"]
    for vertices, outcomes in legacy:
        for index, outcome in enumerate(outcomes, start=1):
            reference = f"old-v{vertices}-{index:02d}"
            region = spellings[index % len(spellings)]
            _register(conn, reference, region, vertices, grid)
            grid += 1
            _evidence(conn, reference, outcome, grid)
            evidence.append({"task": reference, "vertices": vertices, "outcome": outcome})
    pending = []
    for vertices in (4, 8, 6):
        for index in range(1, 9):
            reference = f"task-v{vertices}-{index:02d}"
            region = spellings[index % len(spellings)]
            _register(conn, reference, region, vertices, grid)
            grid += 1
            pending.append({"task": reference, "vertices": vertices, "region": region})
    return {"evidence": evidence, "pending": pending, "next_grid": grid}


def add_late(conn, plan):
    """One late six-vertex rework record, still a completed check of an old task."""
    grid = plan["next_grid"]
    reference = "old-v6-06"
    if surveys.current(conn, reference) is None:
        _register(conn, reference, "柳湾测绘作业区", 6, grid)
        _evidence(conn, reference, "rework", grid + 1)
        grid += 2
    pending = "task-v6-late-01"
    if surveys.current(conn, pending) is None:
        _register(conn, pending, "柳湾", 6, grid)
        grid += 1
    plan["next_grid"] = grid
    return {"evidence": reference, "task": pending}
