import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.skill_gap import Review, build_review, build_strengthening


@pytest.mark.parametrize("name, expected_review, expected_gap", [
    ("evidenced", [("SQL", "有证据"), ("Python", "只是自称")],
     [("SQL", "先不补"), ("指标口径", "要补"), ("实验设计", "要补")]),
    ("claim_only", [("Python", "只是自称")], [("Python", "先核实")]),
    ("missing", [], [("实验设计", "要补")]),
    ("empty", [], []),
])
def test_examples(name, expected_review, expected_gap):
    path = Path(__file__).resolve().parents[1] / "examples" / f"{name}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    review = build_review(data["claim_text"], data["evidence_text"])
    assert [(i.skill, i.status) for i in review.items] == expected_review
    assert all(i.quote in data[f"{i.source}_text"] for i in review.items)
    gap = build_strengthening(review, data["job_text"], interview_passed=True)
    assert [(i.skill, i.action) for i in gap.items] == expected_gap
    assert all(i.job_quote in data["job_text"] for i in gap.items)


def test_interview_gate_requires_boolean_true():
    review = build_review("Python", "")
    for value in (False, "true", 1):
        with pytest.raises(ValueError, match="面试"):
            build_strengthening(review, "Python", interview_passed=value)


def test_original_fragments_and_case_sensitive_match():
    review = build_review("介绍。\n\t本人会 Python！", "sql\n  用 SQL 取数！")
    assert [(i.skill, i.quote) for i in review.items] == [("SQL", "  用 SQL 取数！"), ("Python", "\t本人会 Python！")]
    assert not build_review("python", "Sql").items


def test_forged_fragment_is_rejected():
    payload = build_review("Python", "现场证据 SQL").model_dump()
    payload["items"][0]["quote"] = "编造 SQL 原句"
    with pytest.raises(ValidationError):
        Review.model_validate(payload)
