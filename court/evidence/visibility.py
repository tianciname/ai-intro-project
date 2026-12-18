"""Project a complete case into an authorized role or public analysis view."""
from .submission import usable
from .review import current_fact

def public_case(case):
    return role_case(case, "judge", include_private=False)



def role_case(case, role, include_private=True):
    side = role.split("_")[0] if include_private else ""
    if side not in ("p", "d"):
        side = ""
    evidence = [e for e in case.evidence if usable(e) or (side and e.side == side)]
    ids = {e.id for e in evidence}
    changes = {"evidence": evidence,
               "interpretations": [f if current_fact(f, next(e for e in evidence if e.id == f.evidence_id)) else f.model_copy(update={"state": "pending"})
                                   for f in case.interpretations if f.evidence_id in ids]}
    for actor, key in (("p", "plaintiff"), ("d", "defendant")):
        if actor != side and getattr(case, key + "_state") != "submitted":
            changes[key] = "该方陈述尚未公开提交。"
        if actor != side:
            changes[actor + "_context"] = ""
            if getattr(case, actor + "_argument_state") != "submitted":
                changes[actor + "_argument"] = ""
    return case.model_copy(update=changes)

