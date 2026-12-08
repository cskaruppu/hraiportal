"""Point every test (and the MCP tool server they start) at a throwaway database."""

import os
import tempfile
from pathlib import Path

# Must run before src.config is imported, which reads HR_PORTAL_DB once.
os.environ["HR_PORTAL_DB"] = str(Path(tempfile.mkdtemp(prefix="hrportal-")) / "test.db")
