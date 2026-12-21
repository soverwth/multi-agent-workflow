import hashlib
import io
import json
import zipfile

from backend.app import RequestHandler
from backend.project_records import _encode
from backend.errors import WorkflowError
from test_delivery import DeliveryHttpFixture


class ProjectRecordsTests(DeliveryHttpFixture):
    def bridge(self):
        controller = RequestHandler.service.controller
        discussion = controller.create_run("制作个人任务管理系统")["run_id"]
        controller.run_until_control_point(discussion)
        controller.confirm_requirements(discussion)
        status, body = self.json_call("POST", "/api/task-runs/from-discussion", {
            "discussion_run_id": discussion, "delivery_type": "full-web-project",
            "spec_text": "外部输入不得替代已确认规格", "spec_path": "invalid.json",
        })
        self.assertEqual(status, 201, body)
        return discussion, body["run"]["run_id"], body["source"]["phase1_source"]

    def url(self, rid):
        path = "/api/task-runs/" + rid
        state = self.json_call("GET", path + "/acceptance")[1]["review"]
        return path + "/project-records?revision=" + state["revision"]

    def records(self, rid):
        status, headers, data = self.call("GET", self.url(rid))
        self.assertEqual(status, 200, data[:150])
        self.assertEqual(headers["Cache-Control"], "no-store")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            files = {key: archive.read(key) for key in archive.namelist()}
        checks = files.pop("SHA256SUMS.txt").decode().splitlines()
        self.assertEqual(set(checks), {hashlib.sha256(v).hexdigest() + "  " + k for k, v in files.items()})
        return files

    def test_frozen_prd_survives_edit(self):
        discussion, rid, source = self.bridge()
        before = self.records(rid)
        prd = self.json_call("GET", "/api/runs/" + discussion + "/prd")[1]["prd"]
        status, result = self.json_call("PATCH", "/api/runs/" + discussion + "/prd", {
            "expected_revision": prd["revision"], "title": "后续新增的需求版本",
            "requirements": prd["requirements"], "note": "后续修订",
        })
        self.assertEqual(status, 200, result)
        after = self.records(rid)
        self.assertEqual(before, after)
        snapshot = json.loads(before["需求/讨论归档.json"])
        self.assertEqual(snapshot["revision"], prd["revision"])
        self.assertEqual(snapshot["r1_sha256"], source["r1_sha256"])
        self.assertNotIn("后续修订", str(snapshot))
        self.assertEqual(before["需求/标准PRD.md"].decode().strip(), snapshot["standard"].strip())
        self.assertIn("主流程", snapshot["standard"])
        self.assertEqual(before["需求/精简PRD.md"].decode().strip(), snapshot["brief"].strip())
        self.assertIn("待验证", before["验收/测试报告.md"].decode())

    def test_corrupt_archive_fails_closed(self):
        discussion, rid, source = self.bridge()
        folder = RequestHandler.service.controller.store.data_dir
        (folder / f"{discussion}.{source['archive_sha256']}.archive").write_bytes(b"{}")
        self.assertEqual(self.call("GET", self.url(rid))[0], 409)

    def test_imported_spec_and_stale_review(self):
        rid = "TASK-RUN-RECORDS"
        self._create_full_web_run(rid)
        old = self.url(rid)
        status, result = self.json_call("POST", "/api/delivery/" + rid + "/scaffold", {})
        self.assertEqual(status, 201, result)
        self.assertEqual(self.call("GET", old)[0], 409)
        records = self.records(rid)
        self.assertIn("需求/规格快照.md", records)
        self.assertNotIn("需求/讨论归档.json", records)
        self.assertIn("交付/DELIVERY.md", records)
        self.assertEqual(json.loads(records["交付/MANIFEST.json"])["run_id"], rid)
        self.assertFalse(any(k.endswith((".py", ".sqlite", ".env", ".log")) for k in records))

    def test_secrets_are_filtered_or_refused(self):
        self.assertNotIn(b"example-private", _encode({"password":"example-private", "note":"token=example-private"}))
        with self.assertRaises(WorkflowError):
            _encode("-----BEGIN PRIVATE KEY-----")

    def test_changed_spec_clears_old_discussion(self):
        discussion, rid, source = self.bridge()
        api = RequestHandler.service.task_api
        pid = api.store.get_run(rid)["plan_id"]
        spec = RequestHandler.service.controller.design_snapshot(discussion)[1]
        spec["title"] = "新的任务管理版本"
        record = api.rederive(pid, {"spec": spec, "expected_revision": 1})
        revised = api.store.get_plan_document(record["plan"]["plan_id"])
        self.assertNotIn("phase1_source", revised)
        self.assertNotEqual(revised["input_snapshot"]["spec_sha256"],
                            api.store.get_plan_document(pid)["input_snapshot"]["spec_sha256"])

    def test_reused_runner_inherits_only_missing_project_fields(self):
        from unittest.mock import patch
        _, rid, _ = self.bridge()
        api = RequestHandler.service.task_api
        with patch.object(api, "_check_program_build_available"):
            target = api.create_program_run(rid)["run"]["run_id"]
            api._meta_path(target).unlink()
            api._save_delivery_meta(target, {"project_title": "保留本次标题"})
            api._save_delivery_meta(rid, {"version": "old", "interfaces": ["GET /api/tasks"]})
            self.assertEqual(api.create_program_run(rid)["run"]["run_id"], target)
        meta = api._delivery_meta(target)
        self.assertEqual(meta["delivery_type"], "full-web-project")
        self.assertEqual(meta["project_title"], "保留本次标题")
        self.assertEqual(meta["interfaces"], ["GET /api/tasks"])
        self.assertNotIn("version", meta)
