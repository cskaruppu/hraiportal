"""Retrieval tool the agent uses to ground answers in the HR policy PDFs."""

from langchain_core.tools import tool

from src.ingest import get_vectorstore

TOP_K = 4


def retrieve(query: str, k: int = TOP_K) -> list[dict]:
    docs = get_vectorstore().similarity_search(query, k=k)
    return [
        {
            "source": d.metadata["source"],
            "section": d.metadata["section"],
            "page": d.metadata["page"],
            "text": d.page_content,
        }
        for d in docs
    ]


@tool(response_format="content_and_artifact")
def search_hr_policy(query: str) -> tuple[str, list[dict]]:
    """Search the company's HR policy documents (leave, remote work, medical insurance,
    expense reimbursement, onboarding, code of conduct). Use it for every policy question,
    with a focused search query. Returns excerpts with document, section and page."""
    hits = retrieve(query)
    if not hits:
        return "No matching policy text found.", []
    blocks = [
        f"[Excerpt {i}] Document: {h['source']} | Section: {h['section']} | Page: {h['page']}\n{h['text']}"
        for i, h in enumerate(hits, 1)
    ]
    return "\n\n".join(blocks), hits
