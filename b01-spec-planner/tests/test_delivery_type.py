"""DEL-01：交付类型进入动态计划，且默认契约保持向后兼容。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from b01.dynamic_planner import build_plan_from_spec  # noqa: E402
from b01.plan_validator import validate_plan  # noqa: E402
from b01.spec_input import load_spec  # noqa: E402

FIXTURE = Path(__file__).resolve().parents[1] / "docs" / "fixtures" / "campus-lost-found.spec.json"


class DeliveryTypeTests(unittest.TestCase):
    def setUp(self):
        self.spec = load_spec(FIXTURE)

    def test_default_plan_keeps_single_page_contract(self):
        plan = build_plan_from_spec(self.spec, generated_at="2026-01-01T00:00:00+00:00")
        self.assertEqual(plan["delivery_type"], "single-page")
        delivery = plan["tasks"][-1]
        self.assertIn("index.html", delivery["write_scope"])
        self.assertEqual(delivery["required_test_ids"], ["TC-DELIVERY-01", "TC-WEB-PREVIEW-01"])
        self.assertNotIn("delivery_type", delivery)
        validate_plan(plan)

    def test_full_web_project_changes_delivery_task_scope(self):
        plan = build_plan_from_spec(
            self.spec,
            delivery_type="full-web-project",
            generated_at="2026-01-01T00:00:00+00:00",
        )
        self.assertEqual(plan["delivery_type"], "full-web-project")
        delivery = plan["tasks"][-1]
        self.assertEqual(delivery["delivery_type"], "full-web-project")
        self.assertIn("backend/**", delivery["write_scope"])
        self.assertIn("frontend/**", delivery["write_scope"])
        self.assertIn("TC-FULL-STACK-01", delivery["required_test_ids"])
        validate_plan(plan)

    def test_delivery_type_changes_plan_input_hash(self):
        single = build_plan_from_spec(self.spec, generated_at="2026-01-01T00:00:00+00:00")
        full = build_plan_from_spec(
            self.spec, delivery_type="full-web-project",
            generated_at="2026-01-01T00:00:00+00:00",
        )
        self.assertNotEqual(single["tasks"][-1]["write_scope"], full["tasks"][-1]["write_scope"])


if __name__ == "__main__":
    unittest.main()
