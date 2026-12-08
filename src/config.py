"""Shared setup: paths, .env loading, Windows certificate trust and the Claude model."""

import os
from pathlib import Path

import truststore
from dotenv import load_dotenv

# Your network inspects HTTPS traffic, so Python must trust the Windows
# certificate store; otherwise calls to Anthropic fail with SSL errors.
truststore.inject_into_ssl()

BASE_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BASE_DIR / ".env")

POLICY_DIR = BASE_DIR / "data" / "policies"
MOCK_DIR = BASE_DIR / "data" / "mock"
CHROMA_DIR = BASE_DIR / "chroma_db"
# Cases, assistant analytics and the audit log. HR_PORTAL_DB points tests at a throwaway database.
DB_PATH = Path(os.getenv("HR_PORTAL_DB") or BASE_DIR / "data" / "hr_portal.db")
COLLECTION = "hr_policies"
OLLAMA_URL = "http://127.0.0.1:11434"

# Branding. APP_NAME / COMPANY_NAME in .env override these for another audience; the demo data stays fictional.
APP_NAME = os.getenv("APP_NAME", "").strip() or "TCS AI Intelligence"
COMPANY_NAME = os.getenv("COMPANY_NAME", "").strip() or "TCS AI Lab Innovation"
# Work emails on this domain aren't treated as personal data by the guardrails.
COMPANY_EMAIL_DOMAIN = os.getenv("COMPANY_EMAIL_DOMAIN", "").strip().lower() or "example.com"


def llm_provider() -> str:
    """'ollama' (free, local) or 'anthropic' (Claude API), from LLM_PROVIDER in .env."""
    load_dotenv(BASE_DIR / ".env", override=True)  # pick up .env edits while the app runs
    return os.getenv("LLM_PROVIDER", "ollama").strip().lower()


def ollama_model() -> str:
    return os.getenv("OLLAMA_MODEL", "llama-3.2-3b-it")


def model_name() -> str:
    """The configured model ID, recorded on every trace."""
    if llm_provider() == "anthropic":
        return os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5")
    return ollama_model()


def llm_status() -> tuple[bool, str]:
    """Is the selected LLM usable right now? Returns (ready, label or setup hint)."""
    provider = llm_provider()
    if provider == "anthropic":
        if os.getenv("ANTHROPIC_API_KEY", "").strip():
            return True, f"Claude · {os.getenv('ANTHROPIC_MODEL', 'claude-opus-5-5')}"
        return False, "Add your Anthropic API key to `.env` (`ANTHROPIC_API_KEY=...`), then refresh this page."
    if provider == "ollama":
        import httpx

        try:
            names = [m["name"] for m in httpx.get(f"{OLLAMA_URL}/api/tags", timeout=3).json()["models"]]
        except httpx.HTTPError:
            return False, "Ollama isn't running. Start the Ollama app (or run `ollama serve`), then refresh."
        if not any(n.split(":")[0] == ollama_model().split(":")[0] for n in names):
            return False, f"Model `{ollama_model()}` not found in Ollama. Run `ollama pull {ollama_model()}`."
        return True, f"Local · Ollama {ollama_model()}"
    return False, f"Unknown LLM_PROVIDER `{provider}` in `.env` (use `ollama` or `anthropic`)."


def get_llm():
    if llm_provider() == "ollama":
        from langchain_ollama import ChatOllama

        # Runs on this laptop's CPU: free and private, but slower and less precise than Claude.
        return ChatOllama(model=ollama_model(), base_url=OLLAMA_URL, temperature=0, num_ctx=8192)

    # Claude via LangChain (langchain-anthropic wraps the official Anthropic SDK).
    from langchain_anthropic import ChatAnthropic

    return ChatAnthropic(
        model=os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5"),
        max_tokens=16000,
        # Thinking is always on for Claude Opus 5.5; effort controls depth and speed.
        # "low" keeps policy Q&A fast; raise to "medium"/"high" for harder questions.
        output_config={"effort": os.getenv("ANTHROPIC_EFFORT", "low")},
        # If a request is declined by a safety classifier, the API retries it on a
        # fallback model automatically instead of returning an empty refusal.
        betas=["server-side-fallback-2026-07-01"],
        model_kwargs={"fallbacks": "default"},
    )
