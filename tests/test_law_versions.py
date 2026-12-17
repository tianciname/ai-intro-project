"""法条版本区间：按关键事实发生日判断适用文本，不依赖人工填日期。"""
import unittest
from datetime import date

from court.law import LAWS, applicable, cited_codes
from court.schemas import Docket


class LawVersions(unittest.TestCase):
    def test_civil_code_is_current_after_2021(self):
        info = applicable("C667", date(2023, 5, 1))
        self.assertEqual(info["status"], "current")
        self.assertEqual(info["version"], "2021-01-01 施行")

    def test_copyright_amendment_boundary(self):
        self.assertEqual(applicable("A11", date(2021, 5, 31))["status"], "superseded")
        self.assertEqual(applicable("A11", date(2021, 6, 1))["status"], "current")
        self.assertIn("2010", applicable("A11", date(2021, 5, 31))["version"])

    def test_lending_interpretation_amendment(self):
        before = applicable("L2", date(2020, 12, 31))
        after = applicable("L2", date(2021, 1, 1))
        self.assertEqual(before["status"], "superseded")
        self.assertIn("2015", before["version"])
        self.assertEqual(after["status"], "current")
        self.assertIn("2020", after["version"])

    def test_procedure_amendment_boundary(self):
        self.assertEqual(applicable("P90", date(2019, 1, 1))["status"], "superseded")
        self.assertEqual(applicable("P90", date(2022, 4, 9))["status"], "superseded")
        self.assertEqual(applicable("P90", date(2022, 4, 10))["status"], "current")

    def test_before_any_registered_version(self):
        info = applicable("C667", date(2010, 1, 1))
        self.assertEqual(info["status"], "not_yet")
        self.assertIn("人工核对", info["note"])

    def test_missing_date_only_labels_current_text(self):
        info = applicable("A3")
        self.assertEqual(info["status"], "unknown")
        self.assertIn("现行版本", info["note"])

    def test_every_cited_code_has_a_version_label(self):
        for code in cited_codes():
            self.assertIn(code, LAWS)
            info = applicable(code, date(2024, 1, 1))
            self.assertTrue(info["version"])
            self.assertIn(info["status"], {"current", "superseded", "not_yet", "unknown"})

    def test_simulation_carries_versions(self):
        from court.hearing import simulate

        case = Docket.model_validate({
            "title": "版本测试", "kind": "loan", "occurred": "2020-08-01",
            "plaintiff": "2020年8月1日我借给对方一万元，约定2020年12月1日归还。",
            "defendant": "我收到了转账。",
            "evidence": [{"id": "E01", "name": "借条", "side": "p", "text": "借到一万元，2020年12月1日归还。",
                          "topics": ["agreement", "term"]}],
        })
        report = simulate(case)
        self.assertEqual(report["occurred"], "2020-08-01")
        versions = [item for finding in report["findings"] for item in finding["law_versions"]]
        self.assertTrue(versions)
        # 2020 年发生的借贷，民诉法解释仍适用 2015 年文本。
        procedure = next(item for item in versions if item["code"] == "P90")
        self.assertEqual(procedure["status"], "superseded")


if __name__ == "__main__":
    unittest.main()