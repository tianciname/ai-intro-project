"""Submission readiness and registration defaults, independent of storage."""
from .provenance import original_identity

def usable(evidence):
    return evidence.submission_state == "submitted" and evidence.text_review == "confirmed"


def prepare_registration(evidence, *, filename, original):
    fields = {"source": filename, "origin_id": original_identity(original)}
    if "submission_state" not in evidence.model_fields_set:
        fields["submission_state"] = "private"
    if "text_review" not in evidence.model_fields_set:
        fields["text_review"] = "pending"
    result = evidence.model_copy(update=fields)
    if result.submission_state == "submitted" and result.text_review != "confirmed":
        raise ValueError("正式提交前请先确认材料文字。")
    return result
