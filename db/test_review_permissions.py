"""Exercise the review permissions on a disposable, Unix-socket-only Postgres."""

import asyncio
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, patch

from harness.store import FindingsDB

SCHEMA = Path(__file__).with_name("harness.sql")


class ReviewPermissionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix="seccy-pg-", dir="/tmp")))
        cls.socket = root / "socket"
        cls.socket.mkdir(mode=0o700)
        data = root / "data"
        cls.env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(root),
            "LC_ALL": "C",
        }
        cls.command("initdb", "-D", str(data), "-U", "postgres", "-A", "trust", "--no-locale", "--encoding=UTF8")
        cls.addClassCleanup(cls.command, "pg_ctl", "-D", str(data), "-m", "immediate", "-w", "stop",
                            check=False)
        cls.command("pg_ctl", "-D", str(data), "-l", str(root / "postgres.log"), "-o",
                    f"-c listen_addresses='' -c unix_socket_directories={cls.socket}", "-w", "start")
        if cls.sql("show listen_addresses").stdout.strip():
            raise AssertionError("temporary PostgreSQL must only listen on its private Unix socket")
        cls.apply_schema()
        cls.apply_schema(provision_writer=True)
        cls.sql("""
            create role reviewer_alex login;
            create role reviewer_jo login;
            create role synthetic_observer login;
            insert into harness.runs (id, target) values ('review-test', 'synthetic');
            insert into harness.operations (run_id, method, path) values ('review-test', 'GET', '/synthetic');
        """)

    @classmethod
    def command(cls, *args, check=True):
        result = subprocess.run(args, env=cls.env, text=True, capture_output=True, timeout=30)
        if check and result.returncode:
            raise AssertionError(f"{args[0]} failed:\n{result.stdout}{result.stderr}")
        return result

    @classmethod
    def psql(cls, *args, role="postgres", check=True):
        return cls.command("psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-h", str(cls.socket),
                           "-d", "postgres", "-U", role, *args, check=check)

    @classmethod
    def sql(cls, statement, **kwargs):
        return cls.psql("-c", statement, **kwargs)

    @classmethod
    def apply_schema(cls, *, provision_writer=False):
        writer = ("-v", "rw_password=synthetic-writer-password") if provision_writer else ()
        cls.psql("-v", "ro_password=synthetic-reader-password", *writer, "-f", str(SCHEMA))

    def probe(self):
        return self.sql("insert into harness.probes (op_id) values (1) returning id",
                        role="harness_rw").stdout.strip()

    def pending_verdict(self, evidence="synthetic-evidence.json"):
        evidence_sql = "null" if evidence is None else f"'{evidence}'"
        return self.sql(f"insert into harness.verdicts (probe_id, evidence_ref) values ({self.probe()}, "
                        f"{evidence_sql}) returning id", role="harness_rw").stdout.strip()

    def assert_denied(self, statement, role):
        result = self.sql(statement, role=role, check=False)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("permission denied", result.stderr)

    def test_writer_can_queue_but_cannot_choose_or_update_a_label(self):
        self.assert_denied(f"insert into harness.verdicts (probe_id, label) values ({self.probe()}, 'confirmed')",
                           "harness_rw")
        verdict = self.pending_verdict()
        self.assertEqual(self.sql(f"select label from harness.verdicts where id={verdict}").stdout.strip(),
                         "needs_review")
        self.assert_denied(f"update harness.verdicts set label='confirmed' where id={verdict}", "harness_rw")
        self.assert_denied(f"select harness.review_verdict({verdict}, 'confirmed', 'low')", "harness_rw")
        self.assert_denied(f"select harness.review_verdict({verdict}, 'confirmed', 'low')", "dashboard_ro")
        self.assert_denied(f"select harness.review_verdict({verdict}, 'confirmed', 'low')", "synthetic_observer")

    def test_review_is_attributed_and_only_one_decision_wins(self):
        self.sql("grant harness_reviewer to reviewer_alex, reviewer_jo")
        verdict = self.pending_verdict()
        self.assert_denied(f"update harness.verdicts set label='rejected' where id={verdict}", "reviewer_alex")
        self.assert_denied("select stopped from harness_guardrails.dispatch_policy", "reviewer_alex")

        def decide(role):
            return self.sql(f"select harness.review_verdict({verdict}, 'confirmed', 'medium')",
                            role=role).stdout.strip()

        roles = ("reviewer_alex", "reviewer_jo")
        with ThreadPoolExecutor(len(roles)) as workers:
            results = list(workers.map(decide, roles))
        self.assertCountEqual(results, ["t", "f"])
        reviewer = roles[results.index("t")]
        row = self.sql(f"select label, severity, reviewed_by from harness.verdicts where id={verdict}")
        self.assertEqual(row.stdout.strip(), f"confirmed|medium|{reviewer}")

    def test_unsupported_decision_or_severity_leaves_verdict_pending(self):
        self.sql("grant harness_reviewer to reviewer_alex")
        verdict = self.pending_verdict()
        for arguments, diagnostic in (
            ("'needs_review'", "review decision must be confirmed or rejected"),
            ("'confirmed', 'unrated'", "confirmation requires a valid severity"),
            ("'rejected', 'low'", "rejection takes no severity"),
        ):
            with self.subTest(arguments=arguments):
                result = self.sql(f"select harness.review_verdict({verdict}, {arguments})",
                                  role="reviewer_alex", check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(diagnostic, result.stderr)
        row = self.sql(f"select label, reviewed_by from harness.verdicts where id={verdict}")
        self.assertEqual(row.stdout.strip(), "needs_review|")

    def test_confirm_needs_evidence_but_a_reviewer_can_reject(self):
        self.sql("grant harness_reviewer to reviewer_alex")
        for evidence in (None, " \t "):
            with self.subTest(evidence=evidence):
                verdict = self.pending_verdict(evidence)
                confirm = self.sql(f"select harness.review_verdict({verdict}, 'confirmed', 'low')",
                                   role="reviewer_alex")
                self.assertEqual(confirm.stdout.strip(), "f")
                reject = self.sql(f"select harness.review_verdict({verdict}, 'rejected')", role="reviewer_alex")
                self.assertEqual(reject.stdout.strip(), "t")
                row = self.sql(f"select label, reviewed_by from harness.verdicts where id={verdict}")
                self.assertEqual(row.stdout.strip(), "rejected|reviewer_alex")

    def test_actual_findings_writer_queues_with_database_defaults(self):
        dsn = f"host={self.socket} dbname=postgres user=harness_rw"
        with patch.dict(os.environ, self.env, clear=True), closing(FindingsDB(dsn)) as db:
            db.start_run("writer-test", "synthetic", "test")
            with db.transaction():
                operation = db.add_operation("writer-test", "GET", "/synthetic")
                probe = db.add_probe(operation, "synthetic-user", "synthetic-intent", True)
                db.add_exchange(probe, 200, "synthetic.json", "synthetic.json")
                db.queue_review(probe, "synthetic.json")
            db.finish_run("writer-test", "done")
        row = self.sql(f"select label, is_duplicate, reviewed_by from harness.verdicts where probe_id={probe}")
        self.assertEqual(row.stdout.strip(), "needs_review|f|")

    def test_reapply_revokes_legacy_grants_without_resetting_existing_writer(self):
        self.sql("""
            grant insert, update on all tables in schema harness to harness_rw;
            alter default privileges in schema harness grant insert, update on tables to harness_rw;
        """)
        legacy = self.sql(f"insert into harness.verdicts (probe_id, label) values ({self.probe()}, "
                          "'confirmed') returning id").stdout.strip()
        self.apply_schema()
        self.assert_denied("update harness.verdicts set label='confirmed'", "harness_rw")
        self.sql("create table harness.synthetic_future_table (value text)")
        self.assert_denied("insert into harness.synthetic_future_table values ('synthetic')", "harness_rw")
        self.sql("update harness.runs set status='done', ended_at=now() where id='review-test'", role="harness_rw")
        row = self.sql(f"select label, reviewed_by from harness.verdicts where id={legacy}")
        self.assertEqual(row.stdout.strip(), "confirmed|")
        self.assertTrue(self.pending_verdict())

    def dashboard_backend(self):
        dashboard_dir = str(SCHEMA.parent.parent / "dashboard")
        with patch.object(sys, "path", [dashboard_dir, *sys.path]):
            from backend import Backend

        lab_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (lab_dir / "fixture.yaml").write_text(
            "target: {name: fixture}\nnegatives: [GET /synthetic]\n"
            "findings:\n  - {id: synthetic-hit, endpoint: GET /positive, scope: authz}\n",
            encoding="utf-8",
        )
        settings = {**self.env, "DASHBOARD_DATABASE_URL": f"host={self.socket} dbname=postgres user=dashboard_ro",
                    "LAB_GROUND_TRUTH": str(lab_dir)}
        with patch.dict(os.environ, settings, clear=True):
            backend = Backend()
        backend.lf_metrics = AsyncMock(return_value=[])
        return backend

    def test_dashboard_pages_and_exports_the_same_read_only_selection(self):
        self.sql("""
            insert into harness.runs (id, target) values ('dashboard-fixture', 'fixture');
            insert into harness.operations (run_id, method, path) values ('dashboard-fixture', 'GET', '/synthetic');
            insert into harness.probes (op_id, intent)
              select id, 'synthetic %_ match' from harness.operations where run_id = 'dashboard-fixture';
            insert into harness.verdicts (probe_id, label, severity, evidence_ref)
              select p.id, 'confirmed', 'high', 'synthetic.json'
              from harness.probes p join harness.operations o on o.id = p.op_id
              cross join generate_series(1, 5005) where o.run_id = 'dashboard-fixture';
            insert into harness.verdicts (probe_id, judged_at)
              select p.id, '2000-01-01 00:00:00+00' from harness.probes p
              join harness.operations o on o.id = p.op_id where o.run_id = 'dashboard-fixture';
        """)
        self.addCleanup(self.sql, "delete from harness.runs where id = 'dashboard-fixture'")

        async def check_dashboard():
            backend = self.dashboard_backend()
            try:
                page = await backend.findings("7d", "fp", "FIXTURE-NEG-1", 101)
                self.assertEqual((page["matched"], page["page"], page["pages"]), (5005, 101, 101))
                self.assertEqual(page["counts"]["fp"], 5005)
                self.assertEqual(page["severity"]["high"], 5005)
                self.assertEqual(len(page["rows"]), 5)
                self.assertTrue(all(row["outcome"] == "fp" for row in page["rows"]))
                self.assertEqual((await backend.findings("7d", "fp", "%_", 101, summary=False))["rows"], page["rows"])
                exported = [row async for row in backend.export_findings("7d", "fp", "fixture-neg-1")]
                self.assertEqual(len(exported), 5005)
                self.assertEqual([row["id"] for row in exported[-5:]], [row["id"] for row in page["rows"]])
                self.assertNotIn("request_blob", exported[0])
                pending = await backend.findings("24h", "review", "dashboard-fixture")
                self.assertEqual(pending["matched"], 1)
                self.assertEqual(pending["rows"][0]["judged_at"], 946684800)

                first = await backend.findings("7d", "findings", "dashboard-fixture")
                self.sql(f"delete from harness.verdicts where id = {first['rows'][0]['id']}")
                next_page = await backend.findings("7d", "findings", "dashboard-fixture", 2, cursor=first["next"])
                self.assertEqual(next_page["first"], 50)
                self.assertEqual(next_page["rows"][0]["id"], exported[50]["id"])
                back = await backend.findings("7d", "findings", "dashboard-fixture", cursor=next_page["previous"], previous=True)
                self.assertEqual([row["id"] for row in back["rows"]], [row["id"] for row in first["rows"][1:]])

                self.sql(f"update harness.verdicts set evidence_ref = E' \\t' where id = {exported[-1]['id']}")
                legacy = await backend.findings("7d", "noevidence", "dashboard-fixture")
                self.assertEqual(legacy["matched"], 1)
                self.assertFalse(legacy["rows"][0]["finding"])
                self.assertTrue((await backend._postgres())["harness"])
                self.sql("revoke select on harness.exchanges from dashboard_ro")
                try:
                    self.assertFalse((await backend._postgres())["harness"])
                finally:
                    self.sql("grant select on harness.exchanges to dashboard_ro")
            finally:
                await backend.close()

        asyncio.run(check_dashboard())

    def test_eval_and_run_detail_keep_older_pending_verdicts(self):
        self.sql("""
            insert into harness.runs (id, target, status) values ('large-run', 'fixture', 'done');
            insert into harness.operations (run_id, method, path) values ('large-run', 'GET', '/synthetic');
            insert into harness.probes (op_id) select id from harness.operations where run_id = 'large-run';
        """)
        self.addCleanup(self.sql, "delete from harness.runs where id = 'large-run'")
        probe = self.sql("select p.id from harness.probes p join harness.operations o on o.id = p.op_id "
                         "where o.run_id = 'large-run'").stdout.strip()
        self.sql(f"""
            insert into harness.verdicts (probe_id, label, judged_at, evidence_ref) values
              ({probe}, 'needs_review', now() - interval '1 hour', null),
              ({probe}, 'confirmed', now(), '  '),
              ({probe}, 'rejected', now(), 'ignored.json');
            insert into harness.verdicts (probe_id, label, evidence_ref)
              select {probe}, 'confirmed', 'synthetic.json' from generate_series(1, 5001);
        """)

        async def check():
            backend = self.dashboard_backend()
            try:
                result = await backend.eval_scores("7d")
                detail = await backend.run_detail("large-run")
                for view, score in (("eval", result["runs"][0]), ("detail", detail["score"])):
                    with self.subTest(view=view):
                        self.assertFalse(score["complete"])
                        self.assertIsNone(score["recall"])
                        self.assertEqual(score["counts"]["fp"], 5001)
                        self.assertEqual(score["fps"], {"fixture-neg-1": 5001})
                self.assertEqual(detail["run"]["findings"], 5001)
                self.assertEqual(len(detail["verdicts"]), 5004)
                self.assertEqual(detail["verdicts"][-1]["label"], "needs_review")

                self.sql(f"update harness.verdicts set label = 'rejected' where probe_id = {probe} "
                         "and label = 'needs_review'")
                closed = (await backend.eval_scores("7d"))["runs"][0]
                self.assertTrue(closed["complete"])
                self.assertEqual(closed["recall"], 0)
            finally:
                await backend.close()

        asyncio.run(check())

    def test_eval_keeps_older_runs_and_counts_distinct_hits(self):
        self.sql("""
            insert into harness.runs (id, target, status, started_at)
              values ('older-run', 'fixture', 'done', now() - interval '1 day');
            insert into harness.runs (id, target)
              select 'newer-run-' || i, 'other' from generate_series(1, 1000) i;
            insert into harness.operations (run_id, method, path) values ('older-run', 'GET', '/positive');
            insert into harness.probes (op_id) select id from harness.operations where run_id = 'older-run';
            insert into harness.verdicts (probe_id, label, evidence_ref)
              select p.id, 'confirmed', 'synthetic.json'
              from harness.probes p join harness.operations o on o.id = p.op_id
              cross join generate_series(1, 3) where o.run_id = 'older-run';
        """)
        self.addCleanup(self.sql, "delete from harness.runs where id = 'older-run' or id like 'newer-run-%'")

        async def check():
            backend = self.dashboard_backend()
            try:
                backend.session_rows = AsyncMock(return_value=[{"session_id": "older-run", "cost": 6, "calls": 1}])
                result = await backend.eval_scores("7d")
                self.assertEqual([r["id"] for r in result["runs"]], ["older-run"])
                score = result["runs"][0]
                self.assertEqual(score["found"], {"synthetic-hit": 3})
                self.assertEqual(score["counts"]["tp"], 3)
                self.assertEqual((score["hit"], score["of"], score["recall"]), (1, 1, 1))
                self.assertEqual(score["cost_per_bug"], 6)
            finally:
                await backend.close()

        asyncio.run(check())

    def test_dashboard_counts_the_entire_time_window(self):
        # A fixed clock keeps the first and last buckets independent of the test date.
        now = 1_100_000_123
        start = now - now % 3600 - 23 * 3600
        self.sql(f"""
            insert into harness.runs (id, target) values ('large-window', 'fixture');
            insert into harness.operations (run_id, method, path) values ('large-window', 'GET', '/synthetic');
            insert into harness.probes (op_id) select id from harness.operations where run_id = 'large-window';
            insert into harness.verdicts (probe_id, label, evidence_ref, judged_at, is_duplicate)
              select p.id, 'confirmed', 'synthetic.json', to_timestamp(t), dup
              from harness.probes p join harness.operations o on o.id = p.op_id
              cross join (
                select {start} as t, false as dup from generate_series(1, 20000)
                union all values ({now - 1}, false), ({now}, false), ({start - 1}, false), ({start}, true)
              ) times where o.run_id = 'large-window';
            insert into harness.guardrail_events (run_id, kind, ts)
              select 'large-window', 'scope_denied', to_timestamp({start}) from generate_series(1, 20001);
            insert into harness.guardrail_events (run_id, kind, ts) values
              ('large-window', 'rate_limited', to_timestamp({now - 1})),
              ('large-window', 'kill_switch', to_timestamp({now})),
              ('large-window', 'kill_switch', to_timestamp({start - 1}));
        """)
        self.addCleanup(self.sql, "delete from harness.runs where id = 'large-window'")
        self.addCleanup(self.sql, "delete from harness.guardrail_events where run_id = 'large-window'")

        async def check():
            backend = self.dashboard_backend()
            try:
                backend.usage_rows = AsyncMock(return_value=[
                    dict(ts=start, route="judge", calls=1, tokens=1, cost=10, p50=1, p95=1)])
                with patch("backend.time.time", return_value=now):
                    trends = await backend.trends("24h")
                    guards = (await backend.flows("24h"))["harness"]["guardrails"]
                with self.subTest(view="trends"):
                    self.assertEqual(trends["findings"], [20000] + [0] * 22 + [1])
                    self.assertEqual(trends["totals"]["findings"], 20001)
                    self.assertAlmostEqual(trends["totals"]["cost_per_finding"], 10 / 20001)
                with self.subTest(view="flows"):
                    self.assertEqual(guards["by_kind"], {"scope_denied": 20001, "rate_limited": 1})
                    self.assertEqual(len(guards["recent"]), 25)
                    self.assertEqual(guards["recent"][0]["kind"], "rate_limited")
                # Wider windows also include the one event just before the 24h window.
                for period in ("7d", "30d", "90d"):
                    with self.subTest(period=period), patch("backend.time.time", return_value=now):
                        trends = await backend.trends(period)
                        guards = (await backend.flows(period))["harness"]["guardrails"]
                        self.assertEqual(trends["totals"]["findings"], 20002)
                        self.assertEqual(guards["by_kind"], {"scope_denied": 20001, "rate_limited": 1, "kill_switch": 1})
            finally:
                await backend.close()

        asyncio.run(check())


if __name__ == "__main__":
    unittest.main()
