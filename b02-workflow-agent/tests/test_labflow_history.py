"""Restore the published archive into a disposable workbench, never the developer's data."""
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app import ApplicationService
from backend.delivery_review import DeliveryReview
from backend.project_records import project_records
from backend.labflow_history import AUTO_RUN, BASE_RUN, PREVIOUS_SHA256, MANIFEST_SHA256, CASE

SOURCE = ROOT.parent / "cases" / "LabFlow-V1"
DISCUSSION = "RUN-6C293CAD0E"
ORIGINAL = "TASK-RUN-1B702DDF"
FINAL = "TASK-RUN-0AAFEA66FB0D"


class LabFlowHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve()
        self.root = self.repo / "b02-workflow-agent"
        self.outputs = self.repo / "work/deliverables"
        self.case = self.repo / "cases/LabFlow-V1"
        self.db = self.root / "data/task-state.db"

    def install(self):
        shutil.copytree(SOURCE, self.case)

    def start(self, database=None):
        return ApplicationService(self.root, task_root=database, deliverables_root=self.outputs)

    def test_first_start_restart_and_deletion(self):
        self.install()
        for status in ("imported", "already_imported"):
            service = self.start()
            self.assertEqual(service.restart_report["labflow"], {"status": status})
            self.assertFalse(service.llm_client.enabled())
            api = service.task_api
            self.assertEqual([r["run_id"] for r in service.controller.store.list()], [DISCUSSION])
            self.assertEqual(len(api.list_runs()["runs"]), 5)
            auto = DeliveryReview(api).read(AUTO_RUN)
            self.assertEqual(auto["result"], "reviewed")
            self.assertEqual(auto["parent"], BASE_RUN)
            self.assertTrue(auto["issues"][0]["closed"])
            self.assertEqual(len(auto["automatic"]["passed"]), 7)
            self.assertFalse(auto["automatic"]["needs_probe"])
            self.assertEqual(sum(t["reused"] for t in auto["tasks"]), 22)
            self.assertEqual([c["status"] for r in auto["requirements"] for c in r["cases"]], ["pass"] * 11)
            self.assertEqual(DeliveryReview(api).read(BASE_RUN)["checks"]["failed"], ["REQ-V1-004"])
            self.assertEqual(len(api.observation.list_model_calls(AUTO_RUN)), 1)
            self.assertEqual(len(api.observation.list_model_calls(DISCUSSION)), 28)
            self.assertEqual(len(api.observation.list_model_calls(ORIGINAL)), 27)
            with closing(sqlite3.connect(self.db)) as db:
                for table, count in (("task_run_events", 280), ("task_attempts", 33), ("observations", 165)):
                    self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], count)
            for rid in (ORIGINAL, FINAL):
                run = api.get_run(rid)["run"]
                self.assertEqual((run["completed"], run["total"]), (23, 23))
                expected = SOURCE / "work/labflow-7100/final" / f"replay-{rid}.json"
                self.assertEqual(api.orchestrator.replay(rid), json.loads(expected.read_text("utf-8")))
                t23 = next(task for task in run["tasks"] if task["task_id"] == "T23")
                self.assertFalse(t23["can_reconcile_timeout"])
                self.assertEqual([item["state"] for item in t23["attempts"]],
                                 ["BLOCKED", "BLOCKED", "SUCCEEDED"] if rid == ORIGINAL else ["SUCCEEDED"])
                self.assertTrue(run["package_url"])
                with zipfile.ZipFile(self.outputs / rid / "_package/source.zip") as bundle:
                    self.assertIn("frontend/index.html", bundle.namelist())
                    self.assertIn("backend/app.py", bundle.namelist())
            state = DeliveryReview(api).read(FINAL)
            self.assertEqual(state["result"], "reviewed")
            self.assertEqual([item["status"] for item in state["requirements"]], ["pass"] * 7)
            with patch("backend.repair_job.ROOT", self.repo / "work/repairs"):
                data = project_records(api, service.controller, FINAL, state["revision"])
            with zipfile.ZipFile(io.BytesIO(data)) as bundle:
                fixes = json.loads(bundle.read("执行/故障与修复.json"))
                self.assertEqual(fixes["repairs"][0]["status"], "PASSED")
            self.assertFalse((self.repo / "work/repair-bindings").exists())
        api.delete_run(FINAL)
        self.assertNotIn(FINAL, [row["run_id"] for row in self.start().task_api.list_runs()["runs"]])
        self.assertFalse((self.outputs / FINAL).exists())

    def test_incremental_update_preserves_edits_and_removed_runs(self):
        self.install()
        api = self.start().task_api
        api.delete_run(AUTO_RUN)
        api.delete_run(BASE_RUN)
        api.delete_run(ORIGINAL)
        file = self.outputs / FINAL / "README.md"
        file.write_bytes(b"team edit")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE imported_cases SET digest=? WHERE name=?", (PREVIOUS_SHA256, CASE))
        self.assertEqual(self.start().restart_report["labflow"]["status"], "imported")
        again = self.start()
        self.assertEqual(again.restart_report["labflow"]["status"], "already_imported")
        self.assertEqual(DeliveryReview(again.task_api).read(AUTO_RUN)["result"], "reviewed")
        self.assertFalse((self.outputs / ORIGINAL).exists())
        self.assertEqual(file.read_bytes(), b"team edit")
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT digest FROM imported_cases WHERE name=?", (CASE,)).fetchone()[0],
                             MANIFEST_SHA256)

    def test_keeps_unrelated_history_and_edits(self):
        original = self.start()
        existing = original.controller.create_run("已有的组员项目")["run_id"]
        fixture = ROOT.parent / "b01-spec-planner/docs/fixtures/campus-lost-found.plan.json"
        orch = original.task_api.orchestrator
        plan = orch.load_plan(json.loads(fixture.read_text(encoding="utf-8")))
        rid = orch.create_run(plan["plan_id"])["run_id"]
        before = orch.snapshot(rid)
        discussion = self.root / "data" / (existing + ".json")
        initial = discussion.read_bytes()
        output = self.outputs / rid / "README.md"
        output.parent.mkdir(parents=True)
        output.write_bytes(b"existing project")
        self.install()
        service = self.start()
        self.assertEqual(service.restart_report["labflow"]["status"], "imported")
        self.assertEqual(discussion.read_bytes(), initial)
        self.assertEqual(output.read_bytes(), b"existing project")
        self.assertEqual(service.task_api.orchestrator.snapshot(rid), before)
        changed = self.outputs / FINAL / "README.md"
        changed.write_bytes(b"team edits")
        self.start()
        self.assertEqual(changed.read_bytes(), b"team edits")

    def test_conflicts_roll_back_all_stores_then_retry(self):
        self.install()
        local = self.outputs / FINAL / "frontend/index.html"
        local.parent.mkdir(parents=True)
        local.write_bytes(b"private")
        service = self.start()
        self.assertEqual(service.restart_report["labflow"]["status"], "skipped")
        self.assertEqual(local.read_bytes(), b"private")
        self.assertEqual(service.task_api.list_runs()["runs"], [])
        self.assertEqual(service.controller.store.list(), [])
        for file, table in (("b02-workflow-agent/data/conversation.db", "conversation_messages"),
                            ("b02-workflow-agent/data/baseline-history.db", "r1_baselines"),
                            ("work/repairs/repairs.sqlite", "jobs")):
            with closing(sqlite3.connect(self.repo / file)) as db:
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)
        local.unlink()
        self.assertEqual(self.start().restart_report["labflow"]["status"], "imported")

    def test_other_database_and_corrupted_archive(self):
        self.install()
        service = self.start(self.repo / "other.db")
        self.assertNotIn("labflow", service.restart_report)
        self.assertEqual(service.task_api.list_runs()["runs"], [])
        (self.case / "records/task-state/task_runs.jsonl").write_bytes(b"wrong data")
        service = self.start()
        self.assertEqual(service.restart_report["labflow"]["status"], "skipped")
        self.assertEqual(service.task_api.list_runs()["runs"], [])
        self.assertFalse((self.outputs / FINAL).exists())

    def test_existing_run_id_is_not_overwritten_or_mixed(self):
        service = self.start()
        fixture = ROOT.parent / "b01-spec-planner/docs/fixtures/campus-lost-found.plan.json"
        orch = service.task_api.orchestrator
        plan = orch.load_plan(json.loads(fixture.read_text(encoding="utf-8")))
        orch.create_run(plan["plan_id"], run_id=FINAL)
        before = orch.snapshot(FINAL)
        self.install()
        service = self.start()
        self.assertEqual(service.restart_report["labflow"]["status"], "skipped")
        self.assertEqual(service.task_api.orchestrator.snapshot(FINAL), before)
        self.assertEqual(service.controller.store.list(), [])
        self.assertFalse((self.outputs / ORIGINAL).exists())

    def test_partial_write_failure_removes_only_new_files(self):
        self.install()
        relative = Path("b02-workflow-agent/data") / (DISCUSSION + ".json")
        existing = self.repo / relative
        existing.parent.mkdir(parents=True)
        shutil.copyfile(self.case / relative, existing)
        open_file = Path.open

        def fail_package(path, mode="r", *args, **kwargs):
            if mode == "xb" and path.name == "source.zip":
                raise PermissionError("locked package")
            return open_file(path, mode, *args, **kwargs)

        with patch.object(Path, "open", fail_package):
            service = self.start()
        self.assertIn("locked package", service.restart_report["labflow"]["reason"])
        self.assertEqual(service.task_api.list_runs()["runs"], [])
        self.assertEqual(existing.read_bytes(), (self.case / relative).read_bytes())
        self.assertFalse(list(existing.parent.glob("*.archive")))
        self.assertFalse([p for p in self.outputs.rglob("*") if p.is_file()])
        self.assertEqual(self.start().restart_report["labflow"]["status"], "imported")
