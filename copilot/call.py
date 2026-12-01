"""Call a connector tool from the shell, for sessions where the connector isn't loaded:

    uv run python -m copilot.call <tool_name> '<json arguments>'
    uv run python -m copilot.call add_jobs @jobs.json      # arguments from a file
"""

import json
import sys
from pathlib import Path

from . import mcp_server

TOOLS = {name: getattr(mcp_server, name) for name in (
    "get_run_context", "get_tailor_context", "start_run", "report_progress", "finish_run", "add_jobs", "list_jobs", "get_job", "score_job",
    "get_tailor_queue", "get_cv_outline", "build_tailored_cv", "build_cover_letter", "prepare_job_folder", "render_cover_letter_pdf", "save_tailoring",
    "update_job", "list_answers", "save_answer", "set_master_resume_id", "update_watchlist", "update_board")}


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] not in TOOLS:
        sys.exit(f"usage: python -m copilot.call <{'|'.join(TOOLS)}> [json | @file]")
    raw = sys.argv[2] if len(sys.argv) > 2 else "{}"
    if raw.startswith("@"):
        raw = Path(raw[1:]).read_text(encoding="utf-8")
    result = TOOLS[sys.argv[1]](**json.loads(raw))
    print(json.dumps(result, indent=1, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
