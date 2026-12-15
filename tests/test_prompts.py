"""角色流程配置：结构校验、编排顺序与提示词漂移基线。"""
import json
import unittest

from court import prompts


class PromptConfig(unittest.TestCase):
    def test_configuration_is_valid(self):
        self.assertEqual(prompts.validate(), [])

    def test_baseline_matches_recorded_hashes(self):
        recorded = json.loads(prompts.BASELINE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(recorded, prompts.baseline(),
                         "提示词已变动。确认改动符合预期后运行 python -m court.prompts --baseline")

    def test_schedule_keeps_procedure_order(self):
        plan = prompts.schedule(2)
        self.assertEqual([step["role"] for step in plan],
                         ["judge", "p", "d", "p_lawyer", "d_lawyer",
                          "judge", "p", "d", "d_lawyer", "p_lawyer", "judge"])
        self.assertEqual(plan[0]["action"], "open")
        self.assertEqual(plan[-1]["action"], "review")
        self.assertEqual(plan[3]["phase"], "第 1 轮辩论")
        self.assertEqual(plan[8]["phase"], "第 2 轮辩论")

    def test_statements_keep_side_specific_instructions(self):
        plan = prompts.schedule(1)
        statement = {step["role"]: step["instruction"] for step in plan if step["action"] == "statement"}
        self.assertIn("直接陈述事实", statement["p"])
        self.assertIn("回应对方陈述", statement["d"])

    def test_source_roles_expand_after_the_first_round(self):
        plan = prompts.schedule(1, ("witness", "expert"))
        roles = [step["role"] for step in plan]
        self.assertEqual(roles[5:8], ["judge", "witness", "expert"])
        self.assertEqual(plan[5]["action"], "ask")
        self.assertEqual(plan[6]["action"], "source_review")
        self.assertEqual(len(plan), 11)

    def test_second_round_does_not_repeat_the_inquiry_block(self):
        plan = prompts.schedule(2)
        self.assertEqual([step["action"] for step in plan].count("ask"), 1)

    def test_guide_requires_structured_reply(self):
        for key in prompts.GUIDE_KEYS:
            self.assertIn(key, prompts.GUIDE)
        for outcome in prompts.VERDICT_OUTCOMES:
            self.assertIn(outcome, prompts.VERDICT_GUIDE)

    def test_every_scheduled_combination_has_a_prompt(self):
        for step in prompts.schedule(1, ("witness", "expert")):
            text = prompts.system_prompt(step["role"], step["action"],
                                         verdict=step["action"] == "review")
            self.assertIn(prompts.PERSONAS[step["role"]], text)
            self.assertIn("只模拟本次庭审", text)


if __name__ == "__main__":
    unittest.main()