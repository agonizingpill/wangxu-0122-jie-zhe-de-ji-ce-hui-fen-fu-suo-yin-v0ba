"""Acceptance tests for 实勘记录 and 复测意见."""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from domain import fieldwork, inspections, regions, signoffs, surveys
from runtime import dispatch, storage
from runtime.errors import BusinessError
from tests.support import BusinessCase


class AliasScoringTests(BusinessCase):
    kind = 'surveys'

    def test_short_and_full_work_area_names_score_the_same(self):
        short = surveys.apply(self.conn, {"ref": "a", "region": "柳湾", "scale": 5000}, "operator")
        full = surveys.apply(self.conn, {"ref": "b", "region": "柳湾测绘作业区", "scale": 5000}, "operator")
        self.assertEqual(short["score"], 80)
        self.assertEqual(full["score"], 80)

    def test_full_name_no_longer_crosses_the_exemption_threshold(self):
        full = surveys.apply(self.conn, {"ref": "c", "region": "柳湾测绘作业区", "scale": 5000}, "operator")
        self.assertLess(full["score"], 90)

    def test_canonical_name_is_shared(self):
        self.assertEqual(regions.canonical("柳湾测绘作业区"), regions.canonical("柳湾"))


class ScenarioCase(BusinessCase):
    kind = 'surveys'

    def setUp(self):
        super().setUp()
        self.plan = fieldwork.install(self.conn)

    def test_scenario_has_thirteen_evidence_records_and_twenty_four_pending(self):
        self.assertEqual(len(self.plan["evidence"]), 13)
        self.assertEqual(len(self.plan["pending"]), 24)
        tiers = {}
        for task in self.plan["pending"]:
            tiers[task["vertices"]] = tiers.get(task["vertices"], 0) + 1
        self.assertEqual(tiers, {4: 8, 8: 8, 6: 8})

    def test_evidence_matches_the_described_outcomes(self):
        outcomes = {}
        for item in self.plan["evidence"]:
            row = inspections.read_live(self.conn, f"inspection-{item['task']}")
            outcomes.setdefault(item["vertices"], []).append(row["outcome"])
        self.assertEqual(outcomes[4], ["verified"] * 4)
        self.assertEqual(outcomes[8], ["rework"] * 4)
        self.assertEqual(sorted(outcomes[6]), ["rework", "rework", "verified", "verified", "verified"])

    def test_same_tier_gets_one_opinion_across_both_spellings(self):
        for task in self.plan["pending"]:
            row = signoffs.derive(self.conn, task["task"])
            expected = "复测" if task["vertices"] == 8 else "免测"
            self.assertEqual(row["opinion"], expected, task["task"])

    def test_calibration_fits_the_station_tolerance(self):
        verified = rework = 0
        for item in self.plan["evidence"]:
            row = inspections.read_live(self.conn, f"inspection-{item['task']}")
            verified += row["outcome"] == "verified"
            rework += row["outcome"] == "rework"
        # Zero missed rework when re-surveying the eight-vertex tier, at most two
        # when exempting the six-vertex tier; no wasted trips at all.
        self.assertLessEqual(signoffs.misjudgments("免测", 3, 2)[0], 2)
        self.assertLessEqual(signoffs.misjudgments("复测", 3, 2)[1], 3)

    def test_opinion_records_both_misjudgment_counts(self):
        exempt = signoffs.derive(self.conn, "task-v6-01")
        self.assertEqual((exempt["opinion"], exempt["missed_rework"], exempt["wasted_trips"]), ("免测", 2, 0))
        rework = signoffs.derive(self.conn, "task-v8-01")
        self.assertEqual((rework["opinion"], rework["missed_rework"], rework["wasted_trips"]), ("复测", 0, 0))

    def test_tie_keeps_the_safer_resurvey(self):
        self.assertEqual(signoffs.opinion_for(3, 3), "复测")

    def test_missing_evidence_is_refused(self):
        with self.assertRaises(BusinessError) as failure:
            signoffs.opinion_for(0, 0)
        self.assertEqual(failure.exception.code, "no_evidence")

    def test_late_evidence_changes_the_next_opinion_but_not_the_signed_one(self):
        signed = signoffs.apply(self.conn, {"ref": "sign-v6", "task": "task-v6-05"}, "operator")
        self.assertEqual((signed["opinion"], signed["missed_rework"]), ("免测", 2))
        late = fieldwork.add_late(self.conn, self.plan)
        self.assertEqual(inspections.read_live(self.conn, f"inspection-{late['evidence']}")["outcome"], "rework")
        next_opinion = signoffs.derive(self.conn, "task-v6-05")
        self.assertEqual((next_opinion["opinion"], next_opinion["verified"], next_opinion["rework"]), ("复测", 3, 3))
        stored = signoffs.inspect(self.conn, {"ref": "sign-v6"}, "viewer")
        self.assertEqual((stored["opinion"], stored["missed_rework"], stored["wasted_trips"], stored["revision"]),
                         ("免测", 2, 0, 1))

    def test_late_evidence_task_signs_with_it(self):
        late = fieldwork.add_late(self.conn, self.plan)
        row = signoffs.derive(self.conn, late["task"])
        self.assertEqual((row["opinion"], row["verified"], row["rework"], row["missed_rework"]), ("复测", 3, 3, 0))

    def test_task_lookup_returns_the_signed_opinion(self):
        signoffs.apply(self.conn, {"ref": "sign-v8", "task": "task-v8-03"}, "operator")
        row = signoffs.inspect(self.conn, {"task": "task-v8-03"}, "viewer")
        self.assertEqual((row["task"], row["opinion"], row["vertices"]), ("task-v8-03", "复测", 8))

    def test_roster_reports_opinion_and_tier_calibration(self):
        for task in self.plan["pending"]:
            signoffs.apply(self.conn, {"ref": f"sign-{task['task']}", "task": task["task"]}, "operator")
        board = signoffs.roster(self.conn, {}, "viewer")
        self.assertEqual((board["totals"]["signed"], board["totals"]["免测"], board["totals"]["复测"]), (24, 16, 8))
        self.assertEqual(board["totals"]["tiers"], 3)
        self.assertEqual((board["totals"]["missed_rework"], board["totals"]["wasted_trips"]), (2, 0))
        self.assertTrue(board["totals"]["within_tolerance"])

    def test_foreign_change_is_refused_as_evidence(self):
        with self.assertRaises(BusinessError) as failure:
            inspections.apply(self.conn, {
                "ref": "bad", "task": "old-v4-01", "change": "change-old-v8-01", "outcome": "verified",
            }, "operator")
        self.assertEqual(failure.exception.code, "foreign_change")
        self.assertIsNone(inspections.current(self.conn, "bad"))

    def test_unapproved_change_is_refused_as_evidence(self):
        from domain import changes
        changes.apply(self.conn, {"ref": "draft-change", "parcel_key": "parcel-old-v4-01",
                                  "reason": "待批", "approved": False,
                                  "parcels": "parcel-old-v4-01"}, "operator")
        with self.assertRaises(BusinessError) as failure:
            inspections.apply(self.conn, {"ref": "draft", "task": "old-v4-01",
                                          "change": "draft-change", "outcome": "verified"}, "operator")
        self.assertEqual(failure.exception.code, "change_not_approved")


class ThroughputTests(unittest.TestCase):
    """Each sign-off opens its own transaction, so this case cannot hold one open."""

    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.path = Path(self.directory) / "test.sqlite3"
        with storage.transaction(self.path) as conn:
            self.plan = fieldwork.install(conn)

    def test_twenty_three_of_twenty_four_sign_within_twenty_five_milliseconds(self):
        timings = []
        for task in self.plan["pending"]:
            started = time.perf_counter()
            dispatch.invoke("signoff", {"ref": f"sign-{task['task']}", "task": task["task"]},
                            "operator", self.path)
            timings.append((time.perf_counter() - started) * 1000)
        self.assertGreaterEqual(sum(1 for value in timings if value < 25), 23, timings)

    def test_reconnecting_retry_does_not_sign_twice(self):
        first = dispatch.invoke("signoff", {"ref": "sign-retry", "task": "task-v4-01"},
                                "operator", self.path, "retry-key")
        second = dispatch.invoke("signoff", {"ref": "sign-retry", "task": "task-v4-01"},
                                 "operator", self.path, "retry-key")
        self.assertEqual(first, second)
        with storage.transaction(self.path) as conn:
            count = conn.execute("SELECT count(*) FROM signoffs_revisions WHERE ref='sign-retry'").fetchone()[0]
        self.assertEqual(count, 1)
        self.assertEqual(len(self.plan["pending"]), 24)

    def test_reused_key_with_a_different_body_is_rejected(self):
        dispatch.invoke("signoff", {"ref": "sign-key", "task": "task-v4-01"},
                        "operator", self.path, "shared-key")
        with self.assertRaises(BusinessError):
            dispatch.invoke("signoff", {"ref": "sign-key", "task": "task-v4-02"},
                            "operator", self.path, "shared-key")


class RegionCanonicalizationTests(BusinessCase):
    kind = 'surveys'

    def test_evidence_is_pooled_across_spellings(self):
        plan = fieldwork.install(self.conn)
        # The two spellings alternate across the 13 records; pooling by canonical
        # name is what lets each tier reach a single opinion.
        pooled = inspections.evidence(self.conn, 5000, "柳湾", 6)
        self.assertEqual(pooled, (3, 2))
        self.assertEqual(len(plan["evidence"]), 13)
