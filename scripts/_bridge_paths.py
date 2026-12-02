"""One shared runtime directory; never infer it from the agent working directory."""
import os
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("AGENT_QQ_HOME", str(Path.home() / ".agent-qq-bridge"))).expanduser().resolve()
