"""Run Claude headless to write the morning brief.

Security: the call gets NO tools (not even read), no MCP servers, no skills/slash
commands and no saved session. It can only turn the digest text in the prompt into
text on stdout; the program saves the report itself. It runs from an empty temp
directory so no project files are visible.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from garmin_brief.config import PROJECT_ROOT

SKILL_PATH = PROJECT_ROOT / ".claude" / "skills" / "morning-brief" / "SKILL.md"
TIMEOUT_SECONDS = 240


class ClaudeError(Exception):
    """Claude CLI missing, failed or returned nothing usable."""


def load_skill_body(path: Path = SKILL_PATH) -> str:
    text = path.read_text(encoding="utf-8")
    return re.sub(r"\A---\n.*?\n---\n", "", text, count=1, flags=re.DOTALL).strip()


def build_prompt(digest: dict, skill_body: str) -> str:
    return (
        "You are producing the output of an automated morning job. You have no tools; "
        "reply with the finished brief only, no preamble, no code fences.\n\n"
        "Follow these instructions exactly:\n\n"
        f"{skill_body}\n\n"
        "---\nDIGEST (JSON, the only source of numbers):\n"
        f"{json.dumps(digest, ensure_ascii=False, separators=(',', ':'))}\n"
    )


def build_command(claude_path: str) -> list[str]:
    return [
        claude_path, "-p",
        "--tools", "",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--output-format", "text",
    ]


def run_claude(prompt: str, timeout: int = TIMEOUT_SECONDS) -> str:
    claude = shutil.which("claude")
    if not claude:
        raise ClaudeError("`claude` CLI not found on PATH")
    with tempfile.TemporaryDirectory(prefix="garmin-brief-") as cwd:
        try:
            proc = subprocess.run(
                build_command(claude), input=prompt, capture_output=True,
                text=True, encoding="utf-8", timeout=timeout, cwd=cwd,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ClaudeError(f"claude failed to run: {type(exc).__name__}") from exc
    out = (proc.stdout or "").strip()
    if proc.returncode != 0 or not out:
        raise ClaudeError(f"claude exited with code {proc.returncode} and {'no ' if not out else ''}output")
    return out
