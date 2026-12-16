"""角色与庭审流程的配置层。

提示词、回合顺序、字数上限都放在 data/roles.json。改完运行
`python -m court.prompts --baseline` 更新漂移基线，再跑
`python -m unittest tests.test_prompts` 确认变化是预期的。
"""
import hashlib
import json
import sys
from functools import lru_cache
from pathlib import Path

ROLES_PATH = Path(__file__).resolve().parents[1] / "data" / "roles.json"
BASELINE_PATH = Path(__file__).resolve().parents[1] / "data" / "prompt_baseline.json"
SKILL_PATH = Path(__file__).resolve().parents[1] / "skills" / "court-procedure" / "SKILL.md"

ALL_ROLES = ("judge", "p", "d", "p_lawyer", "d_lawyer", "witness", "expert")
GUIDE_KEYS = ("speech", "topic", "refs", "laws", "reply")
PROCEDURE_ACTIONS = {"open", "statement", "present", "challenge", "debate", "ask",
                     "source_review", "answer", "supplement", "final", "review"}


@lru_cache
def document():
    return json.loads(ROLES_PATH.read_text(encoding="utf-8"))


def _paragraphs(key):
    return "\n" + "\n".join(document()[key]) + "\n"


def personas():
    return dict(document()["personas"])


def steps():
    return dict(document()["steps"])


def limits():
    return dict(document()["limits"])


PERSONAS = personas()
ROLE_STEPS = steps()
GUIDE = _paragraphs("guide")
VERDICT_GUIDE = _paragraphs("verdict_guide")
VERDICT_OUTCOMES = set(document()["outcomes"])
LIMITS = limits()


@lru_cache
def procedure_skill():
    """读取法庭流程 Skill：正文给法官/律师当主持与辩论手册，头部声明可核对的约束。"""
    try:
        text = SKILL_PATH.read_text(encoding="utf-8")
    except OSError:
        return {"meta": {}, "body": "", "sections": {}}
    meta, body = {}, text
    if text.startswith("---"):
        head, _, rest = text.partition("---")[2].partition("---")
        body = rest.strip()
        for line in head.splitlines():
            key, _, value = line.partition(":")
            if key.strip():
                meta[key.strip()] = value.strip()
    sections, title = {}, ""
    for block in body.split("\n## "):
        cleaned = block.strip()
        if not cleaned:
            continue
        lines = cleaned.splitlines()
        title = lines[0].lstrip("# ").strip()
        sections[title] = "\n".join(lines[1:]).strip()
    return {"meta": meta, "body": body, "sections": sections}


def skill_section(name):
    match = next((value for key, value in procedure_skill()["sections"].items() if name in key), "")
    return ("\n【庭审流程：" + name + "】\n" + match + "\n") if match else ""


def system_prompt(role, action, verdict=False):
    """角色人设 + 角色流程 + 通用约束 + 流程 Skill，与 provider.generate 的拼装方式一致。"""
    skill = ""
    if role == "judge":
        skill = "\n【庭审流程手册】\n" + procedure_skill()["body"] + "\n"
    elif role.endswith("_lawyer"):
        skill = skill_section("举证与质证") + skill_section("辩论与质证")
    return (PERSONAS[role] + "\n" + ROLE_STEPS.get(role, "")
            + skill + GUIDE + (VERDICT_GUIDE if verdict else ""))


def _procedure(name):
    spec = document()["procedures"].get(name)
    if spec is None:
        raise KeyError("未登记的流程：" + name)
    return spec


def _instruction(spec, side=None, number=None):
    text = spec.get("instruction")
    if text is None:
        text = spec.get("instructions", {}).get(side, "")
    if number is not None:
        text = text.format(round=number)
    return text


def _turn(name, side=None, number=None):
    spec = _procedure(name)
    if spec.get("role_from_source_roles"):
        raise ValueError("source_review 需要按案卷来源展开，请用 schedule 生成。")
    role = spec.get("role") or spec["role_template"].format(side=side)
    phase = spec.get("phase") or spec["phase_template"].format(round=number)
    return dict(role=role, phase=phase, action=spec["action"],
                instruction=_instruction(spec, side=side, number=number))


def _expand(keys, plan, source_roles=()):
    for key in keys:
        name, _, side = key.partition(":")
        spec = _procedure(name)
        if spec.get("role_from_source_roles"):
            plan.extend(dict(role=role, phase=spec["phase"], action=spec["action"],
                             instruction=spec["instruction"]) for role in source_roles)
            continue
        plan.append(_turn(name, side=side or None))


def round_plan(number, swap_order=False):
    """排一轮辩论。法官决定继续时，按同样的顺序再排一轮。
    swap_order 为 True 时交换先后手（从第二方开始），用于排查顺序偏差。"""
    debate = _procedure(document()["sequence"]["round"])
    orders = debate["order"]
    shift = 1 if swap_order and len(orders) > 1 else 0
    order = orders[(number - 1 + shift) % len(orders)]
    phase = debate["phase_template"].format(round=number)
    return [dict(role=role, phase=phase, action=debate["action"],
                 instruction=debate["instruction"].format(round=number)) for role in order]


def schedule(rounds, source_roles=(), swap_order=False):
    """按配置排出回合：开庭、法庭调查、若干轮辩论、最后陈述、评议。"""
    sequence = document()["sequence"]
    plan = []
    _expand(sequence["opening"], plan, source_roles)
    _expand(sequence.get("investigation", []), plan, source_roles)
    for number in range(1, rounds + 1):
        plan.extend(round_plan(number, swap_order=swap_order))
    _expand(sequence["closing"], plan, source_roles)
    return plan


def validate():
    """结构校验，返回问题列表。空列表表示配置可用。"""
    problems = []
    doc = document()
    for role in ALL_ROLES:
        if role not in doc["personas"]:
            problems.append("缺少角色人设：" + role)
    procedures = doc["procedures"]
    for name, spec in procedures.items():
        action = spec.get("action")
        if action not in PROCEDURE_ACTIONS:
            problems.append(f"流程 {name} 的动作未登记：{action}")
        if not spec.get("instruction") and not all(
                spec.get("instructions", {}).get(side) for side in ("p", "d")):
            problems.append(f"流程 {name} 缺少指令")
        if "phase" not in spec and "phase_template" not in spec:
            problems.append(f"流程 {name} 缺少阶段名")
        if "role" not in spec and "role_template" not in spec and not spec.get("role_from_source_roles") \
                and "order" not in spec:
            problems.append(f"流程 {name} 缺少角色")
    for key in doc["sequence"]["opening"] + doc["sequence"]["closing"] + doc["sequence"].get("investigation", []):
        name = key.partition(":")[0]
        if name not in procedures:
            problems.append("编排引用了未登记的流程：" + name)
    if doc["sequence"].get("round") not in procedures:
        problems.append("编排缺少辩论流程")
    for key in GUIDE_KEYS:
        if key not in GUIDE:
            problems.append("通用约束缺少字段说明：" + key)
    for outcome in VERDICT_OUTCOMES:
        if outcome not in VERDICT_GUIDE:
            problems.append("评议约束缺少结论类型：" + outcome)
    if LIMITS["speech_min"] >= LIMITS["speech_max"]:
        problems.append("发言字数上下限颠倒")
    problems.extend(_skill_problems())
    return problems


def _skill_problems():
    """流程 Skill 不能绕过状态机：声明的动作、必经环节必须和 roles.json 对得上。"""
    skill = procedure_skill()
    if not skill["body"]:
        return ["缺少 skills/court-procedure/SKILL.md，法官主持没有流程手册"]
    problems = []
    allowed = {item.strip() for item in skill["meta"].get("allowed_actions", "").split(",") if item.strip()}
    if allowed != PROCEDURE_ACTIONS:
        problems.append("Skill 声明的动作与代码允许的动作不一致：" +
                        "，".join(sorted(allowed ^ PROCEDURE_ACTIONS)))
    required = [item.strip() for item in skill["meta"].get("required_steps", "").split(",") if item.strip()]
    names = {key.partition(":")[0] for key in
             document()["sequence"]["opening"] + document()["sequence"].get("investigation", []) +
             document()["sequence"]["closing"]} | {document()["sequence"]["round"]}
    for name in required:
        if name not in names:
            problems.append("Skill 要求的必经环节没有排进回合表：" + name)
    if skill["meta"].get("round_policy") not in {"judge", "fixed"}:
        problems.append("Skill 未声明轮数由谁决定（round_policy: judge 或 fixed）")
    return problems


def baseline(rounds=1, source_roles=("witness", "expert")):
    """按实际会出现的「角色×动作」组合，记录系统提示词散列。"""
    seen = {}
    for step in schedule(rounds, source_roles):
        key = step["role"] + ":" + step["action"]
        seen.setdefault(key, system_prompt(step["role"], step["action"],
                                           verdict=step["action"] == "review"))
    return {key: hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] for key, text in sorted(seen.items())}


def write_baseline(path=BASELINE_PATH):
    path.write_text(json.dumps(baseline(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--baseline" in argv:
        path = write_baseline()
        print("已写入基线：" + str(path))
        return 0
    problems = validate()
    if problems:
        print("\n".join(problems))
        return 1
    print("配置校验通过，共 " + str(len(schedule(2, ("witness", "expert")))) + " 个回合（2 轮示例）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())