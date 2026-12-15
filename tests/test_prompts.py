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
                         ["judge", "p", "d", "p", "d", "d", "p", "judge", "p", "d",
                          "p_lawyer", "d_lawyer", "d_lawyer", "p_lawyer",
                          "judge", "p", "d", "judge"])
        self.assertEqual(plan[0]["action"], "open")
        self.assertEqual(plan[3]["action"], "present")
        self.assertEqual(plan[3]["phase"], "法庭调查")
        self.assertEqual(plan[7]["action"], "ask")
        self.assertEqual(plan[10]["phase"], "第 1 轮辩论")
        self.assertEqual(plan[12]["phase"], "第 2 轮辩论")
        self.assertEqual(plan[-4]["action"], "supplement")
        self.assertEqual([step["action"] for step in plan[-3:-1]], ["final", "final"])
        self.assertEqual(plan[-1]["action"], "review")

    def test_statements_keep_side_specific_instructions(self):
        plan = prompts.schedule(1)
        statement = {step["role"]: step["instruction"] for step in plan if step["action"] == "statement"}
        self.assertIn("直接陈述事实", statement["p"])
        self.assertIn("回应对方陈述", statement["d"])

    def test_source_roles_expand_during_the_investigation(self):
        plan = prompts.schedule(1, ("witness", "expert"))
        roles = [step["role"] for step in plan]
        self.assertEqual(roles[7:9], ["witness", "expert"])
        self.assertEqual(plan[7]["action"], "source_review")
        self.assertEqual(plan[9]["action"], "ask")
        self.assertEqual(len(plan), 18)

    def test_investigation_precedes_debate(self):
        plan = prompts.schedule(2)
        actions = [step["action"] for step in plan]
        self.assertLess(actions.index("ask"), actions.index("debate"))
        self.assertLess(actions.index("answer"), actions.index("debate"))
        self.assertGreater(actions.index("final"), max(i for i, a in enumerate(actions) if a == "debate"))

    def test_skill_declares_the_same_procedure(self):
        skill = prompts.procedure_skill()
        self.assertEqual(skill["meta"]["round_policy"], "judge")
        allowed = {item.strip() for item in skill["meta"]["allowed_actions"].split(",")}
        self.assertEqual(allowed, prompts.PROCEDURE_ACTIONS)
        judge = prompts.system_prompt("judge", "open")
        self.assertIn("法庭审理流程手册", judge)
        self.assertIn("最后陈述", judge)
        lawyer = prompts.system_prompt("p_lawyer", "debate")
        self.assertIn("辩论与质证", lawyer)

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