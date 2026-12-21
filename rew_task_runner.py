"""Internal process entry point, also used by the single EXE."""
import json
import os
import sys
from rew_paths import io_path


def main(argv=None):
    if os.name == "nt":
        from rew_win_group import join
        join(os.environ.pop("REWDO_CHILD_GROUP", ""))
    from rew_workflow import run_task
    request_path = io_path((argv or sys.argv[1:])[0])
    request = json.loads(request_path.read_text(encoding="utf-8"))
    def emit(event):
        print("REWDO_EVENT:" + json.dumps(event, ensure_ascii=False), flush=True)
    result = run_task(request["project"], request["out"], request["task"], request.get("args"), emit)
    emit({"type": "completed", "status": result["status"]})
    return {"ok":0, "no_candidate":3, "needs_data":2, "error":1}.get(result["status"], 1)


if __name__ == "__main__":
    raise SystemExit(main())
