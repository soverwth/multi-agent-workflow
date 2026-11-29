"""E-2：观测表与模型调用表的建表、写读、游标过滤与时区校验。"""

import tempfile
import unittest
from pathlib import Path

from b03_implementation.errors import InvalidField
from b03_implementation.observation import ObservationStore

HASH_A = "a" * 64
HASH_B = "b" * 64


def obs(run_id, seq=None, subject="task", occurred_at="2026-11-29T10:00:00.000Z"):
    item = {
        "run_id": run_id,
        "subject_type": subject,
        "subject_id": "T01",
        "obs_type": "state_change",
        "occurred_at": occurred_at,
        "context": {"plan_version": "v1", "input_snapshot": HASH_A},
        "payload": {"event_seq": 3},
    }
    if seq is not None:
        item["seq"] = seq
    return item


def call(run_id, status="success", output_hash=HASH_B, occurred_at="2026-11-29T10:00:01.000Z"):
    return {
        "run_id": run_id,
        "node_id": "T01",
        "role": "技术架构师",
        "provider": "deepseek",
        "model": "deepseek-chat",
        "input_hash": HASH_A,
        "output_hash": output_hash,
        "usage": {"input_tokens": 12, "output_tokens": 34},
        "latency_ms": 100,
        "status": status,
        "occurred_at": occurred_at,
    }


class ObservationStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = ObservationStore(Path(self.temp.name) / "obs.db")

    def test_record_and_list_with_cursor(self):
        for i in range(3):
            self.store.record(obs("RUN-1", seq=i + 1))
        all_rows = self.store.list_observations("RUN-1")
        self.assertEqual([row["seq"] for row in all_rows], [1, 2, 3])
        after = self.store.list_observations("RUN-1", after=1)
        self.assertEqual([row["seq"] for row in after], [2, 3])
        self.assertEqual(all_rows[0]["context"]["input_snapshot"], HASH_A)
        self.assertEqual(all_rows[0]["payload"]["event_seq"], 3)

    def test_auto_seq_and_idempotent_obs_id(self):
        first = self.store.record(obs("RUN-1"))
        second = self.store.record({**obs("RUN-1"), "obs_id": first["obs_id"]})
        self.assertEqual(first["obs_id"], second["obs_id"])
        self.assertEqual(len(self.store.list_observations("RUN-1")), 1)
        self.store.record(obs("RUN-1"))
        self.assertEqual([row["seq"] for row in self.store.list_observations("RUN-1")], [1, 2])

    def test_subject_type_filter(self):
        self.store.record(obs("RUN-1", seq=1, subject="task"))
        self.store.record(obs("RUN-1", seq=2, subject="agent"))
        tasks = self.store.list_observations("RUN-1", subject_type="task")
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["subject_type"], "task")

    def test_reject_unknown_subject_and_naive_timestamp(self):
        with self.assertRaises(InvalidField):
            self.store.record(obs("RUN-1", subject="unknown"))
        with self.assertRaises(InvalidField):
            self.store.record(obs("RUN-1", occurred_at="2026-11-29T10:00:00"))

    def test_model_call_write_read_and_output_hash_filter(self):
        self.store.record_model_call(call("RUN-1"))
        self.store.record_model_call(call("RUN-1", output_hash="c" * 64))
        rows = self.store.list_model_calls("RUN-1")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["status"], "success")
        self.assertEqual(rows[0]["usage"]["input_tokens"], 12)
        by_hash = self.store.list_model_calls("RUN-1", output_hash=HASH_B)
        self.assertEqual(len(by_hash), 1)
        self.assertEqual(by_hash[0]["output_hash"], HASH_B)

    def test_failed_model_call_persists_with_error_code(self):
        failed = call("RUN-1", status="failed")
        failed["usage"] = None
        failed["error_code"] = "MODEL_EMPTY"
        self.store.record_model_call(failed)
        row = self.store.list_model_calls("RUN-1")[0]
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["error_code"], "MODEL_EMPTY")
        self.assertIsNone(row["usage"])

    def test_invalid_call_status_rejected(self):
        with self.assertRaises(InvalidField):
            self.store.record_model_call(call("RUN-1", status="weird"))


if __name__ == "__main__":
    unittest.main()
