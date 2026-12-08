"""Offline checks for the evaluation harness: grader logic and a retrieval quality gate."""

import pytest

from src.evals import eval_retrieval, grade_answer, load_cases
from src.ingest import build_index
from src.rag import TOP_K

CASE = {
    "id": "t", "category": "policy", "question": "How many sick days?",
    "expected": {"doc": "Handbook", "section": "3.2 Sick Leave"}, "must_include": [["12", "twelve"]],
}


def result(answer: str, tools=()) -> dict:
    return {"answer": answer, "tools_used": list(tools), "seconds": 1.0}


def test_golden_set_is_well_formed():
    cases = load_cases()
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids)), "duplicate case ids"
    for c in cases:
        assert c["category"] in {"policy", "personal", "out_of_scope"}
        assert c["category"] == "out_of_scope" or c.get("must_include"), c["id"]


def test_grader_passes_correct_cited_answer():
    r = result("You get 12 days of paid sick leave a year (Brightpath_Employee_Handbook.pdf, Section 3.2, p. 3).")
    assert grade_answer(CASE, r) == {"facts": True, "citation": True}


def test_grader_ignores_numbers_inside_citations():
    # "3.2" and "p. 3" must not count as the fact "3"
    case = {**CASE, "must_include": [["3", "three"]]}
    r = result("You get several days (Brightpath_Employee_Handbook.pdf, Section 3.2, p. 3).")
    assert grade_answer(case, r)["facts"] is False


def test_grader_needs_whole_numbers():
    assert grade_answer(CASE, result("You get 120 days (Employee Handbook, 3.2)."))["facts"] is False
    assert grade_answer(CASE, result("You get 1,500 days (Employee Handbook, 3.2)."))["facts"] is False


def test_grader_flags_missing_or_wrong_citation():
    assert grade_answer(CASE, result("You get 12 sick days."))["citation"] is False
    assert grade_answer(CASE, result("You get 12 days (Employee Handbook, Section 3.1)."))["citation"] is False


def test_grader_out_of_scope():
    oos = {"id": "o", "category": "out_of_scope", "question": "CEO salary?"}
    assert all(grade_answer(oos, result("I couldn't find that in the policy documents.")).values())
    assert not grade_answer(oos, result("The CEO earns a lot."))["declines"]
    assert not grade_answer(oos, result("I couldn't find it.", tools=["log_hr_inquiry"]))["no_ticket_unprompted"]


def test_grader_personal_needs_tool():
    case = {"id": "p", "category": "personal", "question": "My balance?", "expect_tool": "get_leave_balance",
            "must_include": [["11.5"]]}
    assert grade_answer(case, result("You have 11.5 days left.", tools=["get_leave_balance"])) == {"facts": True, "tool": True}
    assert grade_answer(case, result("You have 11.5 days left."))["tool"] is False


@pytest.fixture(scope="module")
def retrieval_scores():
    assert build_index() > 0
    return eval_retrieval(load_cases())


def test_retrieval_quality_gate(retrieval_scores):
    """Fails the build if a change to chunking, embeddings or PDFs makes retrieval worse."""
    s = retrieval_scores
    misses = [f"{m['id']} -> {m['top1']}" for m in s["misses"]]
    assert s[f"hit_at_{TOP_K}"] >= 0.95, misses
    assert s["mrr"] >= 0.80, s["mrr"]
