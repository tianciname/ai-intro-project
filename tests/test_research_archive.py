"""联网检索存证：写入、读取、可达性复查的边界。"""
import os
import unittest
from uuid import uuid4

from court.research import archive, check_source, list_research

SAMPLE = {
    "retrieved_at": "2026-12-15T06:00:00+00:00",
    "support": [{"title": "支持来源", "url": "https://www.court.gov.cn/example",
                 "snippet": "片段", "version": "待核验"}],
    "against": [{"title": "反驳来源", "url": "https://www.gov.cn/example",
                 "snippet": "片段", "version": "待核验"}],
}


@unittest.skipUnless(os.getenv("COURT_TEST_DATABASES") == "1", "requires isolated development databases")
class ResearchArchive(unittest.TestCase):
    def setUp(self):
        self.case_id = "archive-" + uuid4().hex
        self.record_id = archive(self.case_id, "举证责任 借贷", SAMPLE)
        self.assertTrue(self.record_id, "存证写入失败，请检查 MongoDB 配置")

    def tearDown(self):
        from court.storage import documents
        documents().research_records.delete_many({"case_id": self.case_id})

    def test_history_returns_archived_record(self):
        rows = list_research(self.case_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["query"], "举证责任 借贷")
        self.assertEqual(len(rows[0]["support"]), 1)
        self.assertEqual(len(rows[0]["against"]), 1)
        self.assertEqual(rows[0]["checks"], [])
        self.assertEqual(rows[0]["retrieved_at"], SAMPLE["retrieved_at"])

    def test_history_is_scoped_to_one_case(self):
        self.assertEqual(list_research("other-" + uuid4().hex), [])

    def test_check_rejects_url_outside_the_record(self):
        with self.assertRaises(ValueError):
            check_source(self.case_id, self.record_id, "https://example.com/not-archived")

    def test_check_rejects_unknown_record(self):
        with self.assertRaises(LookupError):
            check_source(self.case_id, "0" * 24, "https://www.court.gov.cn/example")


if __name__ == "__main__":
    unittest.main()