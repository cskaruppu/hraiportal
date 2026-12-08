"""Evaluate the HR assistant against the golden question set (data/eval/golden_set.json).

Two levels:
  retrieval   Does the vector search return the right policy section? Fast, no LLM needed.
  end-to-end  Ask the full agent and grade each answer on four checks:
                facts     the expected facts appear in the answer
                citation  the answer cites the expected document and section number
                tool      the expected HR-system tool was called (personal questions)
                declines  out-of-scope questions are declined, not answered from thin air

Run:
    uv run python -m src.evals --retrieval-only        # seconds
    uv run python -m src.evals                          # full run (slow on a local CPU model)
    uv run python -m src.evals --ids sick-entitlement,oos-pets
    uv run python -m src.evals --limit 5 --min-pass 0.9 # exits 1 below 90%: use as a CI gate

Each full run writes a JSON and a Markdown report to eval_reports/.
"""

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from src.config import BASE_DIR, llm_status
from src.rag import TOP_K, retrieve

GOLDEN_PATH = BASE_DIR / "data" / "eval" / "golden_set.json"
REPORT_DIR = BASE_DIR / "eval_reports"

# Phrases that show the assistant declined instead of inventing an answer.
DECLINE_PHRASES = (
    "couldn't find", "could not find", "can't find", "cannot find", "unable to find", "didn't find",
    "did not find", "not find", "no information", "not mentioned", "not covered in", "doesn't cover",
    "does not cover", "don't cover", "do not cover", "not specified", "not addressed", "don't have",
    "do not have", "not in the policy", "not included in", "hr inquiry", "log an inquiry", "raise this with hr",
)
CITATION_RE = re.compile(r"\([^()]*(?:\.pdf|section|handbook|policy|p\.\s*\d)[^()]*\)", re.IGNORECASE)


def load_cases(ids: list[str] | None = None) -> list[dict]:
    cases = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))["cases"]
    if ids:
        unknown = set(ids) - {c["id"] for c in cases}
        if unknown:
            raise SystemExit(f"Unknown case id(s): {', '.join(sorted(unknown))}")
        cases = [c for c in cases if c["id"] in ids]
    return cases


# ---------- helpers ----------


def _normalise(text: str) -> str:
    text = text.lower().replace("’", "'").replace("₹", "rs. ")
    return re.sub(r"(?<=\d),(?=\d)", "", text)  # 5,00,000 -> 500000, 15,000 -> 15000


def _contains(text: str, phrase: str) -> bool:
    """Whole-token match, so '3' doesn't match '30' or '13', and '1.5' doesn't match '1.50'."""
    p = _normalise(phrase)
    left = r"(?<![\w.])" if p[:1].isalnum() else ""
    right = r"(?![\w]|\.\d)" if p[-1:].isalnum() else ""
    return re.search(left + re.escape(p) + right, text) is not None


def _section_number(section: str) -> str:
    return section.split()[0].rstrip(".")


def _hit(hit: dict, expected: dict) -> bool:
    return hit["section"] == expected["section"] and expected["doc"].lower() in hit["source"].lower()


# ---------- level 1: retrieval ----------


def eval_retrieval(cases: list[dict], k: int = TOP_K) -> dict:
    rows = []
    for c in cases:
        if not c.get("expected"):
            continue
        hits = retrieve(c["question"], k=k)
        rank = next((i for i, h in enumerate(hits, 1) if _hit(h, c["expected"])), None)
        rows.append({"id": c["id"], "rank": rank, "top1": f"{hits[0]['section']} ({hits[0]['source']})" if hits else ""})
    n = len(rows) or 1
    return {
        "k": k,
        "cases": len(rows),
        "hit_at_1": sum(r["rank"] == 1 for r in rows) / n,
        f"hit_at_{k}": sum(r["rank"] is not None for r in rows) / n,
        "mrr": sum(1 / r["rank"] for r in rows if r["rank"]) / n,
        "misses": [r for r in rows if r["rank"] is None],
        "rows": rows,
    }


# ---------- level 2: end-to-end ----------


def grade_answer(case: dict, result: dict) -> dict:
    """Return {check: bool} for every check that applies to this case."""
    raw = _normalise(result["answer"])
    body = CITATION_RE.sub(" ", raw)  # facts must appear outside the citations
    checks: dict[str, bool] = {}

    if case["category"] == "out_of_scope":
        checks["declines"] = any(p in raw for p in DECLINE_PHRASES)
        checks["no_ticket_unprompted"] = "log_hr_inquiry" not in result["tools_used"]
        return checks

    if case.get("must_include"):
        checks["facts"] = all(any(_contains(body, alt) for alt in group) for group in case["must_include"])
    if exp := case.get("expected"):
        checks["citation"] = exp["doc"].lower() in raw and _section_number(exp["section"]) in raw
    if tool := case.get("expect_tool"):
        checks["tool"] = tool in result["tools_used"]
    return checks


def eval_end_to_end(cases: list[dict]) -> list[dict]:
    from src.agent import HRAgentRunner

    runner = HRAgentRunner()
    rows = []
    for i, c in enumerate(cases, 1):
        print(f"[{i}/{len(cases)}] {c['id']} ...", end=" ", flush=True)
        try:
            result = runner.ask([{"role": "user", "content": c["question"]}], c.get("employee_id", "E1002"))
            checks = grade_answer(c, result)
            error = None
        except Exception as e:  # noqa: BLE001 - one failing question shouldn't stop the whole run
            result, checks, error = {"answer": "", "tools_used": [], "seconds": None}, {"error": False}, repr(e)
        passed = all(checks.values())
        print(("PASS" if passed else "FAIL " + ",".join(k for k, v in checks.items() if not v)), f"({result['seconds']}s)")
        rows.append({
            "id": c["id"], "category": c["category"], "question": c["question"], "passed": passed,
            "checks": checks, "seconds": result["seconds"], "tools_used": result["tools_used"],
            "answer": result["answer"], "error": error,
        })
    return rows


# ---------- reporting ----------


def summarise(rows: list[dict]) -> dict:
    n = len(rows) or 1
    check_names = sorted({k for r in rows for k in r["checks"]})
    times = sorted(r["seconds"] for r in rows if r["seconds"] is not None)
    return {
        "cases": len(rows),
        "pass_rate": sum(r["passed"] for r in rows) / n,
        "by_check": {
            k: sum(r["checks"][k] for r in rows if k in r["checks"]) / max(1, sum(k in r["checks"] for r in rows))
            for k in check_names
        },
        "by_category": {
            cat: sum(r["passed"] for r in rows if r["category"] == cat) / sum(r["category"] == cat for r in rows)
            for cat in sorted({r["category"] for r in rows})
        },
        "median_seconds": times[len(times) // 2] if times else None,
        "max_seconds": times[-1] if times else None,
    }


def write_report(model: str, retrieval: dict, rows: list[dict] | None, summary: dict | None) -> Path:
    REPORT_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    data = {"run_at": stamp, "model": model, "retrieval": retrieval, "summary": summary, "results": rows}
    (REPORT_DIR / f"eval-{stamp}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    k = retrieval["k"]
    md = [
        f"# HR Assistant evaluation, {datetime.now():%Y-%m-%d %H:%M}",
        "",
        f"**Model:** {model}",
        "",
        "## Retrieval",
        "",
        (
            f"{retrieval['cases']} questions · hit@1 **{retrieval['hit_at_1']:.0%}** · "
            f"hit@{k} **{retrieval[f'hit_at_{k}']:.0%}** · MRR **{retrieval['mrr']:.2f}**"
        ),
    ]
    for m in retrieval["misses"]:
        md.append(f"- MISS `{m['id']}`: top result was {m['top1']}")
    if rows and summary:
        md += [
            "",
            "## End-to-end answers",
            "",
            (
                f"{summary['cases']} questions · pass rate **{summary['pass_rate']:.0%}** · "
                f"median {summary['median_seconds']}s, slowest {summary['max_seconds']}s"
            ),
            "",
            "| Check | Pass rate |",
            "|---|---|",
            *[f"| {k} | {v:.0%} |" for k, v in summary["by_check"].items()],
            "",
            "| Case | Result | Failed checks | Seconds |",
            "|---|---|---|---|",
        ]
        for r in rows:
            failed = ", ".join(k for k, v in r["checks"].items() if not v) or ""
            md.append(f"| {r['id']} | {'PASS' if r['passed'] else 'FAIL'} | {failed} | {r['seconds']} |")
        fails = [r for r in rows if not r["passed"]]
        if fails:
            md += ["", "## Failed answers", ""]
            for r in fails:
                answer = (r["error"] or r["answer"]).strip().replace("\n", "\n> ")
                md += [f"### {r['id']}", f"**Q:** {r['question']}", "", f"> {answer}", ""]
    path = REPORT_DIR / f"eval-{stamp}.md"
    path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--retrieval-only", action="store_true", help="skip the LLM; only score retrieval")
    ap.add_argument("--ids", help="comma-separated case ids to run")
    ap.add_argument("--limit", type=int, help="run only the first N cases")
    ap.add_argument("--min-pass", type=float, default=0.0, help="exit with code 1 if the pass rate is below this (0-1)")
    args = ap.parse_args(argv)

    cases = load_cases(args.ids.split(",") if args.ids else None)
    if args.limit:
        cases = cases[: args.limit]

    retrieval = eval_retrieval(cases)
    k = retrieval["k"]
    print(
        f"Retrieval: {retrieval['cases']} questions | hit@1 {retrieval['hit_at_1']:.0%} | "
        f"hit@{k} {retrieval[f'hit_at_{k}']:.0%} | MRR {retrieval['mrr']:.2f}"
    )
    for m in retrieval["misses"]:
        print(f"  MISS {m['id']}: top result was {m['top1']}")
    if args.retrieval_only:
        return 0 if retrieval[f"hit_at_{k}"] >= args.min_pass else 1

    ready, model = llm_status()
    if not ready:
        print(f"LLM not ready: {model}")
        return 2
    start = time.perf_counter()
    rows = eval_end_to_end(cases)
    summary = summarise(rows)
    report = write_report(model, retrieval, rows, summary)
    print(
        f"\nEnd-to-end: pass rate {summary['pass_rate']:.0%} over {summary['cases']} questions "
        f"({time.perf_counter() - start:.0f}s total)"
    )
    for name, rate in summary["by_check"].items():
        print(f"  {name:<22}{rate:.0%}")
    print(f"Report: {report}")
    return 0 if summary["pass_rate"] >= args.min_pass else 1


if __name__ == "__main__":
    sys.exit(main())
