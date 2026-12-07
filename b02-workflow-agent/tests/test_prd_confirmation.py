"""User signoff belongs to a version and content hash, never an agent signoff."""
import json
import sys
import threading
from pathlib import Path
from urllib.request import Request, ProxyHandler, build_opener
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent)]
from backend.app import ApplicationService, RequestHandler
from backend.prd import build_prd_document
from backend.controller import DiscussionController
from backend.store import BlackboardStore
from backend.errors import WorkflowError


def save_draft(controller):
    run = controller.create_run("校园失物招领平台")
    payload = {"expected_revision": 0, "title": run["idea"],
               "overview": {"problem": "提高物品归还效率", "constraints": "单校响应式 Web", "assumptions": []},
               "proposal": {"summary": "发布、认领和归还"}, "open_questions": [],
               "requirements": [{"req_id": "REQ-01", "title": "物品发布", "description": "用户可以发布物品",
                                 "acceptance": ["缺少标题时拒绝发布"], "priority": "P0"}]}
    return controller.update_prd(run["run_id"], payload), payload


def confirmation(run):
    doc = build_prd_document(run)
    return {"expected_revision": doc["revision"], "expected_content_sha256": doc["content_sha256"], "confirmed": True}


def test_signoff_persists_is_idempotent_and_edits_create_unconfirmed_version(tmp_path):
    controller = DiscussionController(BlackboardStore(tmp_path))
    run, payload = save_draft(controller)
    previous = build_prd_document(run)
    run = controller.confirm_prd(run["run_id"], confirmation(run))
    doc = build_prd_document(run)
    assert doc["revision"] == previous["revision"] == 1
    assert doc["confirmation_status"] == "CONFIRMED"
    assert doc["user_confirmation"]["confirmed_at"]
    assert doc["user_confirmation"]["content_sha256"] == doc["content_sha256"]
    controller.require_prd_confirmation({"run_id": run["run_id"]})
    event_count = len(run["events"])
    again = controller.confirm_prd(run["run_id"], confirmation(run))
    assert len(again["events"]) == event_count
    reloaded = DiscussionController(BlackboardStore(tmp_path)).get(run["run_id"])
    assert build_prd_document(reloaded)["user_confirmation"] == doc["user_confirmation"]
    payload["expected_revision"] = 1
    payload["requirements"][0]["description"] = "用户可以发布物品并保留草稿"
    edited = controller.update_prd(run["run_id"], payload)
    updated = build_prd_document(edited)
    assert updated["revision"] == 2
    assert updated["confirmation_status"] == "UNCONFIRMED"
    historical = next(version for version in updated["versions"] if version["revision"] == 1)
    assert historical["requirements"] == doc["requirements"]
    assert historical["user_confirmation"] == doc["user_confirmation"]
    with pytest.raises(WorkflowError, match="尚未由用户确认"):
        controller.require_prd_confirmation({"run_id": run["run_id"]})


def test_confirmation_rejects_stale_version_content_and_missing_second_confirmation(tmp_path):
    controller = DiscussionController(BlackboardStore(tmp_path))
    run, _ = save_draft(controller)
    for change in ({"expected_revision": 0}, {"expected_content_sha256": "stale"}, {"confirmed": False}):
        with pytest.raises(WorkflowError):
            controller.confirm_prd(run["run_id"], {**confirmation(run), **change})
    assert build_prd_document(controller.get(run["run_id"]))["confirmation_status"] == "UNCONFIRMED"


def test_concurrent_confirmation_creates_one_record_and_old_plan_is_blocked_after_edit(tmp_path):
    service = ApplicationService(tmp_path)
    controller = service.controller
    run, payload = save_draft(controller)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: controller.confirm_prd(run["run_id"], confirmation(run)), range(2)))
    assert results[0]["blackboard"]["prd_confirmations"] == results[1]["blackboard"]["prd_confirmations"]
    stored = controller.get(run["run_id"])
    assert sum(event["type"] == "PRD_USER_CONFIRMED" for event in stored["events"]) == 1
    source = {"run_id": run["run_id"], "r1_sha256": stored["blackboard"]["r1"]["sha256"]}
    with patch.object(service.task_api.store, "get_plan_document", return_value={"phase1_source": source}):
        service.task_api._check_development(plan_id="OLD-PLAN")
        controller.update_prd(run["run_id"], {**payload, "expected_revision": 1})
        with pytest.raises(WorkflowError, match="尚未由用户确认"):
            service.task_api._check_development(plan_id="OLD-PLAN")
        edited = controller.get(run["run_id"])
        controller.confirm_prd(run["run_id"], confirmation(edited))
        with pytest.raises(WorkflowError, match="旧 PRD"):
            service.task_api._check_development(plan_id="OLD-PLAN")


def test_http_confirmation_and_unconfirmed_development_gate(tmp_path):
    service = ApplicationService(tmp_path)
    run, _ = save_draft(service.controller)
    class Handler(RequestHandler):
        pass
    Handler.service = service
    opener = build_opener(ProxyHandler({}))
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def request(path, payload=None):
            req = Request(f"http://127.0.0.1:{server.server_port}{path}",
                          json.dumps(payload).encode() if payload is not None else None,
                          headers={"Content-Type": "application/json"})
            with opener.open(req, timeout=10) as response:
                return json.load(response)
        try:
            with pytest.raises(HTTPError) as error:
                request("/api/task-runs/from-discussion", {"discussion_run_id": run["run_id"]})
            assert error.value.code == 409
            result = request(f"/api/runs/{run['run_id']}/confirm-prd", confirmation(run))
            assert result["prd"]["confirmation_status"] == "CONFIRMED"
            reloaded = request(f"/api/runs/{run['run_id']}/prd")["prd"]
            assert reloaded["user_confirmation"] == result["prd"]["user_confirmation"]
            assert reloaded["revision"] == 1
        finally:
            server.shutdown()
            thread.join()
