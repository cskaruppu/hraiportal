"""Index HR policy PDFs into a local Chroma vector store, keeping page and section metadata.

Run:  uv run python -m src.ingest
"""

import re
from functools import lru_cache

from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader

from src.config import CHROMA_DIR, COLLECTION, POLICY_DIR

# "3. Leave Policy" (chapter) or "3.2 Sick Leave" (section): short, title-like lines.
HEADING_RE = re.compile(r"^(\d+(?:\.\d+)?)\.?\s+([A-Z][A-Za-z ,&()/-]{2,60})$")
NOISE_RE = re.compile(r"^(Page \d+|.{0,60}\(fictional\) - .*)$")  # page footer and sample-PDF header


class LocalEmbeddings(Embeddings):
    """all-MiniLM-L6-v2 running locally via ONNX (no API key, no per-call cost)."""

    def __init__(self):
        self._ef = DefaultEmbeddingFunction()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float(x) for x in v] for v in self._ef(texts)]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


@lru_cache(maxsize=1)
def get_vectorstore() -> Chroma:
    return Chroma(
        collection_name=COLLECTION,
        embedding_function=LocalEmbeddings(),
        persist_directory=str(CHROMA_DIR),
    )


def load_pdf_pages(path) -> list[Document]:
    """One Document per PDF page, with the file name and 1-based page number."""
    reader = PdfReader(str(path))
    return [
        Document(page_content=p.extract_text() or "", metadata={"source": path.name, "page": i})
        for i, p in enumerate(reader.pages, 1)
    ]


def split_into_sections(pages: list[Document]) -> list[Document]:
    """Turn PDF pages into section blocks, each tagged with source, page and section."""
    blocks: list[Document] = []
    heading = "General"  # current "3.2 Sick Leave" (or chapter, if no section yet)
    for page in pages:
        lines: list[str] = []
        # A heading line closes the current block; each page boundary closes it too,
        # so every block sits on one page and keeps an exact page number.
        for raw in [*page.page_content.splitlines(), None]:
            line = raw.strip() if raw is not None else None
            if line is not None and (not line or NOISE_RE.match(line)):
                continue
            m = HEADING_RE.match(line) if line else None
            if line is None or m:
                if text := "\n".join(lines).strip():
                    blocks.append(Document(page_content=text, metadata={**page.metadata, "section": heading}))
                lines = []
                if m:
                    num, title = m.groups()
                    heading = f"{num} {title}" if "." in num else f"{num}. {title}"
                continue
            lines.append(line)
    return blocks


def build_index() -> int:
    """(Re)build the vector index from every PDF in data/policies. Returns chunk count."""
    pdfs = sorted(POLICY_DIR.glob("*.pdf"))
    if not pdfs:
        raise FileNotFoundError(f"No PDFs found in {POLICY_DIR}")
    pages = [p for pdf in pdfs for p in load_pdf_pages(pdf)]
    sections = split_into_sections(pages)
    splitter = RecursiveCharacterTextSplitter(chunk_size=900, chunk_overlap=120)
    chunks = splitter.split_documents(sections)
    for c in chunks:  # prefix the section so retrieval sees the topic, not just the body
        c.page_content = f"{c.metadata['section']}\n{c.page_content}"

    vs = get_vectorstore()
    # Empty the collection in place rather than reset_collection(): a reset deletes and
    # recreates it under a new ID, which breaks any other process (e.g. the running app)
    # still holding the old one.
    if old_ids := vs.get(include=[])["ids"]:
        vs.delete(ids=old_ids)
    ids = [f"{c.metadata['source']}-p{c.metadata['page']}-{i}" for i, c in enumerate(chunks)]
    vs.add_documents(chunks, ids=ids)
    return len(chunks)


def index_size() -> int:
    return get_vectorstore()._collection.count()


if __name__ == "__main__":
    print(f"Indexed {build_index()} chunks from {POLICY_DIR}")
