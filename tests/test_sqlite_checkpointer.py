import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pydantic import ValidationError
from shikigen.app_config import AppConfig, McpConfig, ModelConfig, StorageConfig
from shikigen.checkpoint import make_checkpointer
from shikigen.checkpoint.finalization import finish_checkpoint
from shikigen.persistence import ChatStore


def config_for(path: str) -> AppConfig:
  return AppConfig.model_validate(
    {
      "model": {},
      "mcp": {},
      "storage": {"path": path},
    }
  )


class SqliteCheckpointerTests(unittest.IsolatedAsyncioTestCase):
  async def test_creates_database_and_reads_an_empty_thread(self) -> None:
    with tempfile.TemporaryDirectory() as temp_dir:
      database_path = Path(temp_dir) / "nested" / "deerflow.db"

      async with make_checkpointer(config_for(str(database_path))) as checkpointer:
        checkpoint = await checkpointer.aget_tuple(
          {"configurable": {"thread_id": "thread-1"}}
        )

      self.assertIsNone(checkpoint)
      self.assertTrue(database_path.is_file())

  async def test_persists_across_reopen_and_closes_on_exception(self):
    with tempfile.TemporaryDirectory() as temp_dir:
      config = config_for(str(Path(temp_dir) / "checkpoint.db"))
      thread = {"configurable": {"thread_id": "persisted", "checkpoint_ns": ""}}
      async with make_checkpointer(config) as saver:
        checkpoint = empty_checkpoint()
        checkpoint["channel_values"] = {"answer": 42}
        saved = await saver.aput(thread, checkpoint, {}, {})
      assert isinstance(saver, AsyncSqliteSaver)
      with self.assertRaises(ValueError):
        await saver.conn.execute("SELECT 1")
      with self.assertRaisesRegex(RuntimeError, "caller failed"):
        async with make_checkpointer(config) as saver:
          assert isinstance(saver, AsyncSqliteSaver)
          restored = await saver.aget_tuple(saved)
          self.assertIsNotNone(restored)
          self.assertEqual(restored.checkpoint["channel_values"], {"answer": 42})
          raise RuntimeError("caller failed")
      with self.assertRaises(ValueError):
        await saver.conn.execute("SELECT 1")

  async def test_checkpoint_commit_is_independent_of_business_rollback(self):
    with tempfile.TemporaryDirectory() as temp_dir:
      config = config_for(str(Path(temp_dir) / "shared.db"))
      store = await ChatStore.open(config.storage.path)
      try:
        async with make_checkpointer(config) as saver:
          await store.create_thread("thread-1")
          thread = {"configurable": {"thread_id": "thread-1", "checkpoint_ns": ""}}
          message = HumanMessage(id="question", content="执行任务")
          checkpoint = empty_checkpoint()
          checkpoint["channel_values"] = {
            "messages": [message],
            "business_state": {"goal": "保留业务状态"},
            "branch:to:tools": True,
            "__pending_tasks": ["tools"],
          }
          checkpoint["channel_versions"] = {
            channel: "1" for channel in checkpoint["channel_values"]
          }
          original_config = await saver.aput(
            thread, checkpoint, {"source": "loop", "step": 2}, {}
          )
          pending = AIMessage(id="pending", content="尚未合入的消息")
          await saver.aput_writes(
            original_config, [("messages", pending)], "pending-task"
          )
          original = await saver.aget_tuple(original_config)
          await finish_checkpoint(
            saver, thread_id="thread-1", run_id="run-1", status="cancelled"
          )
          latest = await saver.aget_tuple(thread)
          self.assertNotEqual(latest.config, original_config)
          self.assertEqual(
            latest.checkpoint["channel_values"],
            {
              "messages": [message, pending],
              "business_state": {"goal": "保留业务状态"},
            },
          )
          self.assertEqual(latest.pending_writes, [])
          self.assertEqual(latest.parent_config, original_config)
          self.assertEqual(await saver.aget_tuple(original_config), original)
          with self.assertRaisesRegex(RuntimeError, "business rollback"):
            async with store.transaction() as transaction:
              await transaction.runs.insert_run("run-1", "thread-1", "running")
              raise RuntimeError("business rollback")
          self.assertIsNone(await store.get_run("run-1", "thread-1"))
          self.assertEqual(await saver.aget_tuple(thread), latest)
          self.assertEqual(await store.list_thread_messages("thread-1"), [])
          await finish_checkpoint(
            saver, thread_id="thread-1", run_id="run-1", status="cancelled"
          )
          self.assertEqual(await saver.aget_tuple(thread), latest)
      finally:
        await store.close()

  async def test_setup_failure_closes_connection(self):
    connections = []

    async def fail_setup(saver):
      connections.append(saver.conn)
      raise RuntimeError("setup failed")

    with tempfile.TemporaryDirectory() as temp_dir:
      with patch.object(AsyncSqliteSaver, "setup", fail_setup):
        with self.assertRaisesRegex(RuntimeError, "setup failed"):
          async with make_checkpointer(config_for(str(Path(temp_dir) / "db"))):
            self.fail("Should not yield on setup failure")
      with self.assertRaises(ValueError):
        await connections[0].execute("SELECT 1")

  async def test_explicit_config_creates_independent_connections_without_loading(self):
    with tempfile.TemporaryDirectory() as temp_dir:
      path = Path(temp_dir) / "shared.db"
      config = config_for(str(path))
      with patch("shikigen.checkpoint.provider.load_app_config") as load:
        async with make_checkpointer(config) as first:
          async with make_checkpointer(config) as second:
            self.assertIsInstance(first, AsyncSqliteSaver)
            self.assertIsNot(first, second)
            self.assertIsNot(first.conn, second.conn)
        load.assert_not_called()
      self.assertTrue(path.is_file())

  async def test_omitted_config_uses_loader_once(self):
    with tempfile.TemporaryDirectory() as temp_dir:
      config = config_for(str(Path(temp_dir) / "loaded.db"))
      with patch(
        "shikigen.checkpoint.provider.load_app_config", return_value=config
      ) as load:
        async with make_checkpointer() as saver:
          self.assertIsInstance(saver, AsyncSqliteSaver)
        load.assert_called_once_with()

  def test_config_defaults_and_validation(self):
    config = AppConfig(model=ModelConfig(), mcp=McpConfig())
    self.assertEqual(config.storage.type, "sqlite")
    self.assertEqual(config.storage.path, ".shikigen/data/shikigen.db")
    for invalid in (
      {"type": "memory"},
      {"type": "unknown"},
      {"path": ""},
      {"typo": True},
    ):
      with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
        StorageConfig.model_validate(invalid)
