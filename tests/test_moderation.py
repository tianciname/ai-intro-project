import unittest
from unittest.mock import patch

from court.live import Move, Room, schedule
from court.moderation import decide
from court.schemas import Docket


DOCKET = Docket(title="借款练习", plaintiff="我主张被告归还借款。", defendant="我认为这不是借款。")
FINDING = {"key": "agreement", "title": "借款合意", "state": "missing", "next": "请补充借款约定。"}


def debate(number):
    return [{"phase": f"第 {number} 轮辩论", "role": role, "topic": "agreement",
             "refs": ["E01"], "laws": [], "content": "请核对借款约定。"}
            for role in ("p_lawyer", "d_lawyer")]


class AdaptiveHearingTest(unittest.TestCase):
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
        room = Room(DOCKET, "court", schedule(4), adaptive_limit=4)
        with patch("court.live.decide", side_effect=lambda events, findings, limit, provider: decide(events, [], limit)):
            while not room.final:
                room.advance(Move(revision=room.index))
        self.assertEqual(room.view()["debated"], 1)
        self.assertTrue(any(event["phase"] == "法庭询问" for event in room.events))
        self.assertTrue(any(event["phase"] == "归纳与评议" for event in room.events))
        decisions = [event for event in room.events if event.get("procedural")]
        self.assertEqual([(event["role"], event["direction"]) for event in decisions], [("judge", "review")])
        self.assertEqual(room.index, len([event for event in room.events
                                         if event["role"] != "clerk" and not event.get("procedural")]))

    def test_judge_reopens_next_debate_on_a_valid_focus(self):
        room = Room(DOCKET, "court", schedule(4), adaptive_limit=4)
        with patch("court.moderation.chat", return_value={"action": "continue", "focus": "agreement"}):
            while not room.debate_decisions:
                room.advance(Move(revision=room.index), moderator=object())
        record = room.events[-1]
        self.assertEqual((record["role"], record["origin"], record["topic"], record["direction"]),
                         ("judge", "model", "agreement", "continue"))
        self.assertTrue(record["procedural"])
        self.assertEqual(room.view()["next"]["focus"], "agreement")

    def test_fixed_mode_preserves_requested_round_count(self):
        room = Room(DOCKET, "court", schedule(2))
        while not room.final:
            room.advance(Move(revision=room.index))
        self.assertEqual(room.view()["debated"], 2)
        self.assertFalse(room.debate_decisions)
