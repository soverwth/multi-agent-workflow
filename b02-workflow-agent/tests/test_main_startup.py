import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend.app import ApplicationService


class MainStartupTests(unittest.TestCase):
    @patch.dict(os.environ, {"SE_WORKFLOW_LLM_ENABLED": "1", "DEEPSEEK_API_KEY": "unused-test-value"})
    def test_blank_start_and_isolated_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "app"
            data = root / "data"
            data.mkdir(parents=True)
            first = ApplicationService(root)
            config = first.llm_client.config.public()
            self.assertFalse(any(config.values()))
            self.assertEqual(first.controller.store.list(), [])
            self.assertEqual(first.task_api.store.list_runs(), [])
            self.assertEqual(ApplicationService(root).data_dir, data)
            with closing(sqlite3.connect(data / "task-state.db")) as db:
                db.execute("CREATE TABLE imported_cases (name TEXT PRIMARY KEY, digest TEXT)")
                db.execute("INSERT INTO imported_cases VALUES ('sample', 'test')")
                db.commit()
            original = data / "RUN-ABC.json"
            original.write_text("{}", encoding="utf8")
            clean = ApplicationService(root)
            self.assertEqual(clean.data_dir, data / "main")
            self.assertEqual(clean.task_api.db_path, data / "main/task-state.db")
            self.assertEqual(clean.controller.store.list(), [])
            self.assertEqual(clean.task_api.store.list_runs(), [])
            self.assertEqual(ApplicationService(root).data_dir, clean.data_dir)
            self.assertTrue(original.exists())
