"""材料定位：字段边界、模型上下文呈现与接口登记。"""
import unittest

from pydantic import ValidationError

from court.provider import material_entry
from court.schemas import Docket, Evidence, Locator


def make_evidence(**locator):
    return Evidence.model_validate({
        "id": "E01", "name": "送货单", "side": "p", "text": "2024 年 5 月 6 日改期送货。",
        "topics": ["basis"], "locators": [locator],
    })


class LocatorRules(unittest.TestCase):
    def test_page_only_is_allowed(self):
        entry = make_evidence(page=2)
        self.assertEqual(entry.locators[0].page, 2)

    def test_timecode_is_allowed(self):
        entry = make_evidence(start_ms=12000, end_ms=18000, label="司机陈述")
        self.assertEqual(entry.locators[0].end_ms, 18000)

    def test_end_without_start_is_rejected(self):
        with self.assertRaises(ValidationError) as caught:
            make_evidence(end_ms=5000)
        self.assertIn("开始时间", str(caught.exception))

    def test_end_before_start_is_rejected(self):
        with self.assertRaises(ValidationError):
            make_evidence(start_ms=9000, end_ms=9000)

    def test_empty_locator_is_rejected(self):
        with self.assertRaises(ValidationError):
            Locator.model_validate({})

    def test_page_must_be_positive(self):
        with self.assertRaises(ValidationError):
            make_evidence(page=0)

    def test_locator_count_is_capped(self):
        with self.assertRaises(ValidationError):
            Evidence.model_validate({
                "id": "E01", "name": "多页合同", "side": "p", "text": "合同共二十一页。",
                "topics": ["basis"], "locators": [{"page": index} for index in range(1, 22)],
            })


class LocatorContext(unittest.TestCase):
    def test_material_entry_carries_page_and_clock(self):
        evidence = Evidence.model_validate({
            "id": "E03", "name": "证人录音", "side": "d", "text": "司机称已改期。",
            "topics": ["basis"], "category": "witness",
            "locators": [{"start_ms": 12000, "end_ms": 18000, "label": "改期"},
                         {"page": 3}],
        })
        entry = material_entry(evidence)
        self.assertEqual(entry["定位"], "00:12–00:18 改期；第 3 页")

    def test_evidence_without_locator_has_no_key(self):
        evidence = Evidence.model_validate({
            "id": "E01", "name": "借条", "side": "p", "text": "借到一万元。", "topics": ["agreement"],
        })
        self.assertNotIn("定位", material_entry(evidence))

    def test_docket_accepts_locators(self):
        docket = Docket.model_validate({
            "title": "送货争议", "kind": "general",
            "plaintiff": "对方逾期送货。", "defendant": "已按改期送货。",
            "evidence": [{"id": "E01", "name": "送货单", "side": "p", "text": "改期至 5 月 6 日。",
                          "topics": ["basis"], "locators": [{"page": 1, "label": "改期批注"}]}],
        })
        self.assertEqual(docket.evidence[0].locators[0].label, "改期批注")


class LocatorRoute(unittest.TestCase):
    def test_route_is_registered(self):
        from court import workspace

        paths = [getattr(route, "path", "") for route in workspace.router.routes]
        self.assertTrue(any("evidence/{evidence_id}/locators" in path for path in paths), paths)


if __name__ == "__main__":
    unittest.main()