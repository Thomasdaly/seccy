"""Review queue behavior with synthetic verdicts and no service connections."""

import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from backend import Backend, make_buckets
from demo import DemoBackend


class ReviewQueueTests(IsolatedAsyncioTestCase):
    async def test_run_metrics_distinguish_missing_data_from_free_calls(self):
        backend = Backend()
        self.addAsyncCleanup(backend.close)
        run = dict(id="sample", started_at=100, ended_at=200, target="synthetic", findings=1)
        backend.run_row = AsyncMock(return_value=(run, []))
        backend.verdict_rows = AsyncMock(return_value=[dict(label="confirmed", evidence_ref="file")])
        backend.lf_metrics = AsyncMock(return_value=[])
        for data, expected in [
            ([], (None, None, None)),
            ([("0", "142")], (1, 142, 0)),
            ([("0.125", "54"), ("0.25", "46")], (2, 100, 0.375)),
            ([("0.125", "54"), (None, "46")], (2, 100, None)),
            ([("invalid", None)], (1, None, None)),
        ]:
            with self.subTest(data=data):
                backend.lf_metrics.return_value = [
                    dict(name="step", count_count=1, sum_totalTokens=t, sum_totalCost=c) for c, t in data]
                detail = await backend.run_detail("sample")
                row = detail["run"]
                self.assertEqual((row["calls"], row["tokens"], row["cost"]), expected)
                self.assertEqual(row["cost_per_finding"], expected[2])
        backend.lf_metrics.side_effect = RuntimeError("private mock detail")
        failed = await backend.run_detail("sample")
        self.assertIsNone(failed["run"]["cost"])
        self.assertNotIn("private mock detail", str(failed))

    async def test_flow_runs_keep_unknown_spend_distinct_from_zero(self):
        backend = DemoBackend()
        self.addAsyncCleanup(backend.close)
        backend.session_rows = AsyncMock(return_value=[])
        rows = (await backend.flows("7d"))["runs"]
        self.assertTrue(rows)
        for row in rows:
            self.assertIsNone(row["calls"])
            self.assertIsNone(row["tokens"])
            self.assertIsNone(row["cost"])
            self.assertIsNone(row["cost_per_finding"])

    async def test_old_pending_work_stays_visible_outside_the_findings_range(self):
        backend = DemoBackend()
        self.addAsyncCleanup(backend.close)
        old_time = time.time() - 180 * 86400
        older = dict(backend.verdicts[0], id=1, judged_at=old_time, label="needs_review", evidence_ref=None)
        newer = dict(older, id=2, judged_at=old_time + 1, evidence_ref="synthetic.json")
        closed = dict(older, id=3, label="rejected", reviewed_by="synthetic-reviewer")
        backend.verdicts = [newer, closed, older]

        findings = await backend.findings("24h")

        self.assertEqual(findings["rows"], [])
        self.assertEqual(findings["totals"]["findings"], 0)
        self.assertEqual(findings["totals"]["needs_review"], 2)
        pending = (await backend.findings("24h", "review"))["rows"]
        self.assertEqual([row["id"] for row in pending], [1, 2])
        self.assertEqual([row["evidence_ref"] for row in pending], [None, "synthetic.json"])
        self.assertFalse(any(row["finding"] for row in pending))

    async def test_page_and_export_use_the_same_filter_and_stable_order(self):
        backend = DemoBackend()
        self.addAsyncCleanup(backend.close)
        fixture = dict(backend.verdicts[0], judged_at=time.time() - 10, label="confirmed",
                       evidence_ref="synthetic.json", is_duplicate=False, severity="high")
        backend.verdicts = [dict(fixture, id=i) for i in range(1, 110)]
        page = await backend.findings("7d", "findings", "HIGH", 2)
        self.assertEqual(page["matched"], 109)
        self.assertEqual(page["totals"]["findings"], 109)
        self.assertEqual([r["id"] for r in page["rows"]], list(range(59, 9, -1)))
        exported = [r async for r in backend.export_findings("7d", "findings", "HIGH")]
        self.assertEqual([r["id"] for r in exported], list(range(109, 0, -1)))
        empty = await backend.findings("7d", "findings", "no match", 2)
        self.assertEqual((empty["page"], empty["matched"], empty["rows"]), (1, 0, []))

    async def test_review_queue_next_page_keeps_its_place_when_a_verdict_is_closed(self):
        backend = DemoBackend()
        self.addAsyncCleanup(backend.close)
        fixture = dict(backend.verdicts[0], judged_at=time.time() - 360 * 86400, label="needs_review")
        backend.verdicts = [dict(fixture, id=i) for i in range(1, 62)]
        first = await backend.findings("24h", "review")
        backend.verdicts[0]["label"] = "rejected"
        second = await backend.findings("24h", "review", page=2, cursor=first["next"])
        self.assertEqual((second["matched"], second["first"], second["last"]), (60, 50, 60))
        self.assertEqual([row["id"] for row in second["rows"]], list(range(51, 62)))

    async def test_trends_reports_the_actual_window_and_highest_model_p95(self):
        now = 1_800_000_123.0
        start = make_buckets("24h", now)[0][0]
        backend = Backend()
        self.addAsyncCleanup(backend.close)
        backend.usage_rows = AsyncMock(return_value=[
            dict(ts=start, route="judge", calls=900, tokens=900, cost=0, p50=1, p95=10),
            dict(ts=start, route="judge", calls=1, tokens=1, cost=0, p50=3, p95=90),
        ])
        backend.error_rows = AsyncMock(return_value=[])
        backend.route_totals = AsyncMock(return_value=[dict(route="judge", p95=10), dict(route="judge", p95=90)])
        backend.harness = AsyncMock(return_value={"available": True, "finding_counts": {0: 1}})
        with patch("backend.time.time", return_value=now):
            payload = await backend.trends("24h")
        self.assertEqual(payload["window"], {"start": start, "end": now})
        self.assertEqual(payload["p95_basis"], "max_model_p95")
        self.assertEqual(payload["p95"]["judge"][0], 90)
        self.assertEqual(payload["totals"]["p95"]["judge"], 90)
        self.assertEqual(payload["totals"]["findings"], 1)
        backend.harness.assert_awaited_once_with(start, now, 3600)
        backend.usage_rows.assert_awaited_once_with(start, now, "hour")

    async def test_health_restores_samples_and_source_incidents_after_restart(self):
        now = time.time()
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"DASHBOARD_HEALTH_DB": str(Path(tmp) / "health.sqlite3")}):
            first = Backend()
            self.addAsyncCleanup(first.close)
            for t, ok, detail in [
                (now - 90_000, False, {}), (now - 90, True, {}),
                (now - 60, True, {"api_error": "private fixture"}), (now - 30, False, {}),
            ]:
                await first._record_health(t, [dict(name="langfuse", ok=ok, ms=6, detail=detail)])
            second = Backend()
            self.addAsyncCleanup(second.close)
            up = dict(name="langfuse", ok=True, ms=6, detail={})
            await second._record_health(now, [up])
            second.snapshot = {"at": now, "services": [up], "disk": {}}
            second._checks = AsyncMock(return_value=[])
            payload = await second.health()
            self.assertEqual(payload["services"][0]["samples"], 4)
            self.assertEqual(payload["services"][0]["uptime"], 0.75)
            self.assertEqual(payload["history_storage"], "persistent")
            incidents = {(i["name"], i["state"]) for i in payload["incidents"]}
            self.assertTrue({("langfuse", "degraded"), ("langfuse", "down"), ("langfuse", "recovered"),
                             ("langfuse-data", "down"), ("langfuse-data", "recovered")} <= incidents)
            self.assertNotIn("private fixture", str(payload["incidents"]))

    async def test_health_saves_buffered_samples_after_storage_recovers(self):
        now = time.time()
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"DASHBOARD_HEALTH_DB": str(Path(tmp) / "health.sqlite3")}):
            first = Backend()
            self.addAsyncCleanup(first.close)
            up = dict(name="ollama", ok=True, ms=6, detail={})
            down = dict(up, ok=False)
            await first._record_health(now - 90, [up])
            with patch("backend.save_samples", side_effect=OSError), self.assertLogs("dashboard", "WARNING"):
                await first._record_health(now - 60, [down])
            self.assertEqual(first.history_storage, "unavailable")
            self.assertEqual(first.history["ollama"][-1][1], False)
            await first._record_health(now - 30, [up])
            second = Backend()
            self.addAsyncCleanup(second.close)
            await second._record_health(now, [up])
            self.assertEqual(second.history_storage, "persistent")
            self.assertEqual([ok for _, ok, _ in second.history["ollama"]], [True, False, True, True])

    async def test_health_does_not_relabel_an_ongoing_outage_when_the_window_rolls(self):
        now = time.time()
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"DASHBOARD_HEALTH_DB": str(Path(tmp) / "health.sqlite3")}):
            first = Backend()
            self.addAsyncCleanup(first.close)
            down = dict(name="ollama", ok=False, ms=10, detail={})
            await first._record_health(now - 86430, [down])
            await first._record_health(now - 86370, [down])
            second = Backend()
            self.addAsyncCleanup(second.close)
            up = dict(down, ok=True)
            await second._record_health(now, [up])
            second.snapshot = {"at": now, "services": [up], "disk": {}}
            second._checks = AsyncMock(return_value=[])
            result = await second.health()
            self.assertEqual(result["services"][0]["samples"], 2)
            self.assertEqual(result["incidents"], [{"at": now, "name": "ollama", "state": "recovered"}])
