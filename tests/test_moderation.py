import unittest
from unittest.mock import patch

from court.live import Move, Room, schedule
from court.moderation import close_repeated_focus, decide, suggestion
from court.schemas import Docket


DOCKET = Docket(title="借款练习", plaintiff="我主张被告归还借款。", defendant="我认为这不是借款。")
FINDING = {"key": "agreement", "title": "借款合意", "state": "missing", "next": "请补充借款约定。"}


def debate(number):
    return [{"phase": f"第 {number} 轮辩论", "role": role, "topic": "agreement",
             "refs": ["E01"], "laws": [], "content": "请核对借款约定。"}
            for role in ("p_lawyer", "d_lawyer")]


class AdaptiveHearingTest(unittest.TestCase):
    def test_repeated_focus_is_closed_without_a_fixed_round_cap(self):
        prior = [{"action": "continue", "focus": "agreement"},
                 {"action": "continue", "focus": "agreement"}]
        decision = {"action": "continue", "focus": "agreement", "rounds": 3}
        closed = close_repeated_focus(prior, decision)
        self.assertEqual((closed["action"], closed["focus"], closed["source"]),
                         ("review", None, "rules"))
        self.assertIn("连续三轮", closed["reason"])
        other = {"action": "continue", "focus": "performance", "rounds": 3}
        self.assertEqual(close_repeated_focus(prior, other)["action"], "continue")

    def test_repeated_arguments_close_and_retain_evidence_gap(self):
        events = debate(1) + debate(2) + debate(3)
        self.assertEqual(decide(events, [FINDING], 4)["action"], "review")
        self.assertIn("连续两轮", decide(events, [FINDING], 4)["reason"])

    def test_model_cannot_choose_a_topic_outside_the_docket(self):
        with patch("court.moderation.chat", return_value={"action": "continue", "focus": "outside"}):
            decision = decide(debate(1), [FINDING], 4, provider=object())
        self.assertEqual((decision["action"], decision["source"], decision["focus"]),
                         ("continue", "rules", "agreement"))

    def test_model_can_recommend_review_but_cannot_override_cap(self):
        with patch("court.moderation.chat", return_value={"action": "review", "focus": None}) as chat:
            suggested = decide(debate(1), [FINDING], 4, provider=object())
            capped = decide(debate(1) + debate(2) + debate(3) + debate(4),
                            [FINDING], 4, provider=object())
        self.assertEqual((suggested["action"], suggested["source"]), ("review", "agent"))
        self.assertIn("上限", capped["reason"])
        self.assertEqual(chat.call_count, 1)

    def test_no_open_issue_can_finish_after_both_sides_and_questions(self):
        room = Room(DOCKET, "court", schedule(4), adaptive=True, max_rounds=4)
        with patch("court.live.decide", side_effect=lambda events, findings, limit, provider: decide(events, [], limit)):
            while not room.final:
                room.advance(Move(revision=room.index))
        self.assertEqual(room.view()["debated"], 1)
        self.assertTrue(any(event["phase"] == "法庭调查" for event in room.events))
        self.assertTrue(any(event["phase"] == "归纳与评议" for event in room.events))
        decisions = [event for event in room.events if event.get("procedural")]
        self.assertEqual([(event["role"], event["direction"]) for event in decisions], [("judge", "review")])
        self.assertEqual(room.events[-2]["phase"], "宣判")
        self.assertEqual(room.index + 1, len([event for event in room.events
                                              if event["role"] != "clerk" and not event.get("procedural")]))

    def test_first_round_gets_a_second_round_before_review(self):
        room = Room(DOCKET, "court", schedule(1), adaptive=True)
        with patch("court.moderation.chat", return_value={"action": "review", "focus": None}):
            while not room.debate_decisions:
                room.advance(Move(revision=room.index), moderator=object())
        record = room.events[-1]
        self.assertEqual((record["role"], record["origin"], record["direction"]),
                         ("judge", "local", "continue"))
        self.assertIn("第 2 轮辩论", [entry["phase"] for entry in room.plan])

    def test_judge_reopens_next_debate_on_a_valid_focus(self):
        room = Room(DOCKET, "court", schedule(4), adaptive=True, max_rounds=4)
        with patch("court.moderation.chat", return_value={"action": "continue", "focus": "agreement"}):
            while not any(item["source"] == "agent" for item in room.debate_decisions):
                room.advance(Move(revision=room.index), moderator=object())
        record = room.events[-1]
        self.assertEqual((record["role"], record["origin"], record["topic"], record["direction"]),
                         ("judge", "model", "agreement", "continue"))
        self.assertTrue(record["procedural"])
        self.assertEqual(room.view()["next"]["focus"], "agreement")

    def test_unlimited_mode_opens_another_round_on_judge_request(self):
        room = Room(DOCKET, "court", schedule(1), adaptive=True)
        with patch("court.moderation.chat", return_value={"action": "continue", "focus": "agreement"}):
            while not any(item["source"] == "agent" for item in room.debate_decisions):
                room.advance(Move(revision=room.index), moderator=object())
        phases = [entry["phase"] for entry in room.plan]
        self.assertIn("第 2 轮辩论", phases)
        self.assertLess(phases.index("第 2 轮辩论"), phases.index("最后陈述"))
        self.assertIsNone(room.max_rounds)

    def test_no_cap_still_closes_when_arguments_repeat(self):
        decision = decide(debate(1) + debate(2) + debate(3), [FINDING], None)
        self.assertEqual(decision["action"], "review")
        self.assertIn("连续两轮", decision["reason"])

    def test_fixed_mode_preserves_requested_round_count(self):
        room = Room(DOCKET, "court", schedule(2))
        while not room.final:
            room.advance(Move(revision=room.index))
        self.assertEqual(room.view()["debated"], 2)
        self.assertFalse(room.debate_decisions)

    def test_complex_case_rotates_focus_after_same_topic_repeats(self):
        findings = [FINDING, {"key": "delivery", "title": "实际交付", "state": "conflict", "next": "核对流水。"}]
        events = [
            {"phase": "第 1 轮辩论", "role": "p_lawyer", "topic": "agreement",
             "refs": ["E01"], "laws": [], "content": "先看借条。"},
            {"phase": "第 1 轮辩论", "role": "d_lawyer", "topic": "agreement",
             "refs": ["E02"], "laws": [], "content": "借条有疑点。"},
            {"phase": "法官主持", "role": "judge", "direction": "continue",
             "topic": "agreement", "content": "下一轮继续借款合意。", "procedural": True,
             "refs": [], "laws": []},
            {"phase": "第 2 轮辩论", "role": "p_lawyer", "topic": "agreement",
             "refs": ["E03"], "laws": [], "content": "补充流水。"},
            {"phase": "第 2 轮辩论", "role": "d_lawyer", "topic": "agreement",
             "refs": ["E04"], "laws": [], "content": "流水有重复。"},
            {"phase": "法官主持", "role": "judge", "direction": "continue",
             "topic": "agreement", "content": "下一轮继续借款合意。", "procedural": True,
             "refs": [], "laws": []},
        ]
        with patch("court.moderation.chat", return_value={"action": "continue", "focus": "agreement"}):
            decision = decide(events, findings, None, provider=object())
        self.assertEqual((decision["action"], decision["focus"], decision["source"]),
                         ("continue", "delivery", "rules"))
        self.assertIn("尚未充分辩论", decision["reason"])

    def test_suggestion_gets_total_round_count_not_recent_window(self):
        seen = {}

        def fake(provider, system, body):
            seen.update(body)
            return {"action": "continue", "focus": "agreement"}

        with patch("court.moderation.chat", side_effect=fake):
            suggestion(object(), [FINDING], debate(1), rounds_done=7)
        self.assertEqual(seen["已完成辩论轮次"], 7)
