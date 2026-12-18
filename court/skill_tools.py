"""Trusted local skill helpers, using role-filtered native court data."""
from functools import lru_cache
import importlib.util
from pathlib import Path

from .law import LAWS, TOPICS, topics_for
from .evidence_policy import public_case, role_case

ROOT = Path(__file__).resolve().parents[1] / "skills"
HELPERS = {name: ROOT / name / "scripts" / "prepare.py" for name in (
    "evidence-review", "argument-response", "hearing-review",
    "party-statement", "hearing-moderation", "clerk-record")}


@lru_cache
def helper(name):
    # Paths are a static allowlist; no model text or user filename is executed.
    path = HELPERS[name]
    spec = importlib.util.spec_from_file_location("court_skill_" + name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.prepare


def turn_skills(role, action):
    if role in ("p_lawyer", "d_lawyer") and action == "debate":
        return ("evidence-review", "argument-response")
    if role == "judge":
        if action == "review":
            return ("hearing-review",)
        if action in ("open", "ask", "supplement"):
            return ("hearing-moderation",)
    if role in ("p", "d") and action in ("statement", "present", "challenge", "answer", "final"):
        return ("party-statement",)
    return ()


def native_input(case, role, action, history, report=None):
    case = role_case(case, role)
    public = public_case(case)
    topics = ({f["key"]: f["question"] for f in report["findings"]} if report
              else {k: TOPICS[k].question for k in topics_for(case.kind)})
    data = {"role": role, "action": action, "topics": topics,
            "plaintiff": case.plaintiff, "defendant": case.defendant,
            "evidence": [{"id": e.id, "name": e.name, "side": e.side, "text": e.text[:1600],
                          "topics": list(e.topics)} for e in public.evidence],
            "laws": {code: {} for code in LAWS},
            "history": [{k: e[k] for k in ("seq", "role", "content", "topic", "refs", "laws", "reply",
                                          "phase", "origin", "model") if k in e} for e in history]}
    side = role.split("_")[0]
    if side in ("p", "d"):
        data[side + "_context"] = getattr(case, side + "_context")
    return data


def prepare_turn(case, step, history, report):
    data = native_input(case, step["role"], step["action"], history, report)
    results = {}
    for name in turn_skills(step["role"], step["action"]):
        try:
            results[name] = {"ok": True, "data": compact_index(helper(name)(data))}
        except (ValueError, TypeError, OSError) as exc:
            # Preserve the court turn and disclose incomplete preparation.
            results[name] = {"ok": False, "error": str(exc)}
    return results


def compact_index(value):
    """The original context already carries excerpts and speeches; do not duplicate them."""
    if isinstance(value, dict):
        return {k: compact_index(v) for k, v in value.items() if k not in {"text", "content"}}
    if isinstance(value, list):
        return [compact_index(item) for item in value]
    return value


def check_record(case, events):
    try:
        return helper("clerk-record")(native_input(case, "clerk", "record", events))
    except (ValueError, TypeError, OSError) as exc:
        return {"checked": False, "error": str(exc), "written_to_record": False}
