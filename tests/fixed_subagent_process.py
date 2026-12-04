"""实际进程退出后恢复固定task审批；仅替换外部模型边界。"""

import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import patch

from langchain_core.messages import AIMessage
from runtime_fixtures import ToolModel
from shikigen.app_config import load_app_config
from shikigen.runtime import open_runtime


async def main():
  config_path = Path(sys.argv[1])
  phase = sys.argv[2]
  receipt_path, target_path = map(Path, sys.argv[3:])
  if phase == "pause":
    responses = [
      AIMessage(
        content="",
        tool_calls=[
          {
            "name": "task",
            "args": {"description": "write approved file", "agent_type": "bash"},
            "id": "process-delegation",
          }
        ],
      ),
      AIMessage(
        content="",
        tool_calls=[
          {
            "name": "write_file",
            "args": {"path": str(target_path), "content": "after process restart"},
            "id": "process-child-write",
          }
        ],
      ),
    ]
  else:
    responses = [AIMessage(content="child done"), AIMessage(content="parent done")]
  model = ToolModel(responses=responses)
  with patch("shikigen.core.agent.create_chat_model", return_value=model):
    async with open_runtime(load_app_config(config_path)) as runtime:
      if phase == "pause":
        thread_id = await runtime.threads.create_thread()
        execution = await runtime.runs.start_run(thread_id, "delegate")
        snapshot = await runtime.runs.wait_run(execution)
        history = await runtime.runs.list_run_events(thread_id, execution.run_id)
        required = next(
          event["content"]
          for event in history
          if event["event_type"] == "approval_required"
        )
        receipt = {
          "thread_id": thread_id,
          "run_id": execution.run_id,
          "required": required,
          "status": snapshot["status"],
        }
      else:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        responses = {
          pending["id"]: {
            "decisions": [
              {"type": "approve"} for _ in pending["value"]["action_requests"]
            ]
          }
          for pending in receipt["required"]["interrupts"]
        }
        execution = await runtime.runs.resume_run(
          receipt["thread_id"], receipt["run_id"], responses
        )
        receipt["status"] = (await runtime.runs.wait_run(execution))["status"]
      receipt_path.write_text(json.dumps(receipt), encoding="utf-8")


if __name__ == "__main__":
  asyncio.run(main())
