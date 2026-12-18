import copy
from contextlib import contextmanager
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException
from court.evidence_policy import public_case, role_case, fingerprint, confirmed_facts, review_fact
from court.hearing import simulate, _independent_groups
from court.live import Room, Move
from court.prompts import schedule
from court.provider import context_for, Provider, ProviderError, generate
from court.rag import EvidenceRetriever, retrieve_for_turn
from court.research import search_docket
from court.schemas import Docket, Evidence, FactInterpretation, Locator
from court import workspace
from court.evidence import api as evidence_api


class EvidencePolicyTest(unittest.TestCase):
    def setUp(self):
        self.case = Docket(title="提交与核验示例", kind="general", plaintiff="请求履行合同", defendant="对方说法待核",
            plaintiff_state="private", p_context="SECRET_P_CONTEXT", d_context="SECRET_D_CONTEXT",
            p_argument="SECRET_P_ARGUMENT", p_argument_state="private", evidence=[
                Evidence(id="E01", name="公开合同", text="约定交付两台设备。", side="p", topics=["basis"], source="contract.png", locators=[Locator(page=1)]),
                Evidence(id="E02", name="SECRET_P_MATERIAL", text="SECRET_P_TEXT", side="p", topics=["breach"], submission_state="private"),
                Evidence(id="E03", name="SECRET_D_MATERIAL", text="SECRET_D_TEXT", side="d", topics=["breach"], submission_state="private"),
                Evidence(id="E04", name="UNREVIEWED", text="UNCLEAR_TEXT", side="d", topics=["loss"], text_review="pending"),
            ])
        self.step = next(s for s in schedule(1) if s["role"] == "judge")
        self.report = simulate(self.case)

    def fact(self, **changes):
        evidence = self.case.evidence[0]
        return FactInterpretation(id="Fexample", evidence_id="E01", quote="约定交付两台设备。",
            interpretation="约定交付数量为两台。", locator_index=0, source_hash=fingerprint(evidence), **changes)

    def test_arguments_are_private_unless_explicitly_published(self):
        case = Docket(title="默认私有意见", plaintiff="请求核实", defendant="情况不明", p_argument="DEFAULT_PRIVATE_STRATEGY")
        self.assertNotIn("DEFAULT_PRIVATE_STRATEGY", json.dumps(simulate(case)))
        self.assertEqual(role_case(case, "p").p_argument, "DEFAULT_PRIVATE_STRATEGY")
        self.assertEqual(role_case(case, "d").p_argument, "")

    def test_public_analysis_removes_unsubmitted_and_unreviewed_text(self):
        text = json.dumps(self.report)
        for secret in ("SECRET_P", "SECRET_D", "UNCLEAR_TEXT", "UNREVIEWED"):
            self.assertNotIn(secret, text)
        self.assertEqual([e.id for e in public_case(self.case).evidence], ["E01"])

    def test_role_views_and_room_view_hide_other_private_materials(self):
        own = role_case(self.case, "p")
        self.assertEqual({e.id for e in own.evidence}, {"E01", "E02"})
        self.assertEqual(own.d_context, "")
        room = Room(self.case, "judge", schedule(1))
        text = json.dumps(room.view()["docket"].model_dump())
        self.assertNotIn("SECRET", text)

    def test_model_context_and_helper_indices_use_only_allowed_materials(self):
        for role in ("judge", "p", "d", "p_lawyer", "d_lawyer"):
            step = next(s for s in schedule(1) if s["role"] == role)
            ctx = context_for(self.case, step, [], self.report)
            self.assertEqual({e["编号"] for e in ctx["材料"]}, {"E01"})
            text = json.dumps(ctx)
            if role not in ("p", "p_lawyer"):
                self.assertNotIn("SECRET_P", text)
            if role not in ("d", "d_lawyer"):
                self.assertNotIn("SECRET_D", text)
            self.assertNotIn("UNCLEAR_TEXT", text)

    def test_retrieval_filters_even_an_index_built_from_private_materials(self):
        index = EvidenceRetriever()
        case = self.case.model_copy(deep=True)
        case.evidence[1].text = "SECRET_P_TEXT " * 200
        index.add_evidence(case.evidence)
        bundle = retrieve_for_turn(case, self.step, [], self.report, evidence_retriever=index)
        self.assertFalse(any(h["evidence_id"] != "E01" for h in bundle["evidence_chunks"]))
        self.assertNotIn("SECRET", json.dumps(search_docket(case, "SECRET_P_TEXT")))

    def test_confirmed_meaning_requires_review_and_never_changes_authenticity(self):
        case = self.case.model_copy(update={"interpretations": [self.fact()]})
        self.assertEqual(confirmed_facts(case), [])
        updated, fact = review_fact(case, "Fexample", expected_revision=0, state="confirmed",
            interpretation="只说明约定数量，不证明实际交付。", reviewer="human-1")
        self.assertEqual(len(confirmed_facts(updated)), 1)
        self.assertEqual(updated.evidence[0].status, "pending")
        self.assertEqual(fact.review_log[0]["reviewer"], "human-1")
        with self.assertRaises(RuntimeError):
            review_fact(updated, "Fexample", expected_revision=0, state="rejected", interpretation="修改", reviewer="human-1")

    def test_source_edit_invalidates_confirmation_and_review_cannot_reuse_old_quote(self):
        case = self.case.model_copy(update={"interpretations": [self.fact(state="confirmed")]}, deep=True)
        case.evidence[0].text = "约定交付三台设备。"
        self.assertEqual(confirmed_facts(case), [])
        self.assertEqual(role_case(case, "p").interpretations[0].state, "pending")
        with self.assertRaises(ValueError):
            review_fact(case, "Fexample", expected_revision=0, state="confirmed", interpretation="两台", reviewer="human")

    def test_image_interpretation_needs_locator_and_verified_text(self):
        fact = self.fact().model_copy(update={"locator_index": None})
        case = self.case.model_copy(update={"interpretations": [fact]})
        with self.assertRaises(ValueError):
            review_fact(case, fact.id, expected_revision=0, state="confirmed", interpretation="待核", reviewer="human")

    def test_unconfirmed_fact_reference_is_blocked_before_recording(self):
        case = self.case.model_copy(update={"interpretations": [self.fact()]})
        raw = dict(speech="请核对《公开合同》中约定的交付数量，并说明现有记录是否足以证明履行。", topic="basis", refs=["E01"], laws=[], reply=None, fact_refs=["Fexample"])
        with patch("court.provider.chat", return_value=raw), self.assertRaises(ProviderError):
            generate(Provider(model="test"), self.step, case, [], self.report)

    def test_fact_context_excludes_review_identity_and_audit_log(self):
        fact = self.fact(state="confirmed", reviewed_by="PRIVATE_REVIEWER_ID", review_log=[{"reviewer": "PRIVATE_REVIEWER_ID"}])
        case = self.case.model_copy(update={"interpretations": [fact]})
        ctx = context_for(case, self.step, [], self.report)
        self.assertEqual(ctx["已核对事实解释"][0]["id"], "Fexample")
        self.assertNotIn("PRIVATE_REVIEWER_ID", json.dumps(ctx))

    def test_same_origin_cannot_gain_independent_source_count(self):
        a = self.case.evidence[0].model_copy(update={"origin_id": "sha256:same", "source_group": "a"})
        b = a.model_copy(update={"id": "E99", "source_group": "b"})
        self.assertEqual(len(_independent_groups([a, b])), 1)

    def test_manual_group_still_unites_different_files(self):
        a = self.case.evidence[0].model_copy(update={"origin_id": "file-a", "source_group": "same-conversation"})
        b = a.model_copy(update={"id": "E99", "origin_id": "file-b"})
        self.assertEqual(len(_independent_groups([a, b])), 1)

    def test_statement_becomes_public_only_after_actual_statement_turn(self):
        room = Room(self.case, "p", schedule(1))
        room.advance(Move(revision=0))
        self.assertEqual(room.case.plaintiff_state, "private")
        room.advance(Move(revision=1, speech="本人正式陈述：请求按合同履行交付义务。"))
        self.assertEqual(room.case.plaintiff_state, "submitted")

    def test_api_requires_literal_quote_and_records_review(self):
        row = {"docket": self.case.model_dump(mode="json"), "seat": "p"}
        class Database:
            def execute(self, sql, args):
                if sql.startswith("UPDATE court_cases"):
                    row["docket"] = args[0].obj
                return self
        @contextmanager
        def database(): yield Database()
        with patch.object(evidence_api, "database", database), patch.object(evidence_api, "require_case", return_value=row):
            bad = workspace.FactDraft(evidence_id="E01", quote="原文没有这句话", interpretation="错误解释")
            with self.assertRaises(HTTPException): evidence_api.add_interpretation("case", bad, {"id":"owner"})
            draft = workspace.FactDraft(evidence_id="E01", quote="约定交付两台设备。", interpretation="待核约定数量", locator_index=0)
            added = evidence_api.add_interpretation("case", draft, {"id":"owner"})
            fact = added["interpretation"]
            result = evidence_api.decide_interpretation("case", fact.id, workspace.FactDecision(expected_revision=0, state="confirmed", interpretation="只证明合同约定"), {"id":"owner"})
            self.assertEqual(result["interpretation"].revision, 1)
            self.assertEqual(row["docket"]["interpretations"][0]["review_log"][0]["reviewer"], "owner")

    def test_registration_defaults_private_pending_and_hashes_original(self):
        row = {"docket": self.case.model_dump(mode="json"), "seat": "p"}
        class Database:
            def execute(self, sql, args):
                if sql.startswith("UPDATE court_cases"):
                    row["docket"] = args[0].obj
                return self
            def fetchone(self): return None
        @contextmanager
        def database(): yield Database()
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "asset").write_bytes(b"same original file")
            material = {"id":"asset", "filename":"source.png", "version":0, "evidence_code":None}
            with patch.object(workspace,"database",database), patch.object(workspace,"require_case",return_value=row), \
                 patch.object(workspace,"require_material",return_value=material), \
                 patch.object(workspace,"attachments",return_value=Path(directory)), \
                 patch.object(workspace,"documents",return_value=Mock()):
                result = workspace.confirm_material("case","asset",Evidence(id="E05",name="摘录",text="原文",side="p",topics=[]),{"id":"owner"})
                item = result["evidence"]
                self.assertEqual(item["submission_state"],"private")
                self.assertEqual(item["text_review"],"pending")
                self.assertEqual(item["status"],"pending")
                self.assertTrue(item["origin_id"].startswith("sha256:"))


if __name__ == "__main__": unittest.main()
