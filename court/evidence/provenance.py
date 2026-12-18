"""Original hashes and union of identical or explicitly related sources."""
from hashlib import sha256
import json

def original_identity(data):
    return "sha256:" + sha256(data).hexdigest()

def fingerprint(evidence):
    data = {k: evidence.model_dump(mode="json")[k] for k in ("id", "text", "source", "locators", "origin_id")}
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def independent_groups(items):
    """Union identical originals and explicitly declared source groups; count roots once."""
    parents = {}
    def root(key):
        parents.setdefault(key, key)
        if parents[key] != key:
            parents[key] = root(parents[key])
        return parents[key]
    for e in items:
        keys = [("id", e.id)]
        if e.origin_id:
            keys.append(("origin", e.origin_id))
        if e.source_group.strip():
            keys.append(("group", e.source_group.strip()))
        for key in keys[1:]:
            parents[root(key)] = root(keys[0])
    groups = {}
    for e in items:
        groups.setdefault(root(("id", e.id)), []).append(e)
    return groups

