"""Start a separate preview with no inherited model credentials or main project data."""
import os
from pathlib import Path
import runpy
import sys
import subprocess

root = Path(__file__).resolve().parent
if __name__ == "__main__":
    for key in list(os.environ):
        if key.startswith("SE_WORKFLOW_LLM_") or key in {"DEEPSEEK_API_KEY", "B06_EVIDENCE_SUITE", "B06_EVIDENCE_KEY"}:
            os.environ.pop(key, None)
    os.environ["SE_WORKFLOW_LLM_ENABLED"] = "false"
    from preview_docker import connect
    try:
        if connect():
            print("7210 Docker:", os.environ["PREVIEW_DOCKER_VERSION"])
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print("本地 Docker 不可用，修复保持暂停。", error)
    os.chdir(root / "b02-workflow-agent")
    sys.path.insert(0, str(Path.cwd()))
    sys.argv = ["backend.app", "--host", "127.0.0.1", "--port", "7210",
                "--execution-mode", "mock", "--version", "local-preview",
                "--deliverables-root", str(root / "work" / "deliverables")]
    runpy.run_module("backend.app", run_name="__main__")
