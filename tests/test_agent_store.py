"""智能体配置存储的快照隔离、原子提交、版本冲突与取消契约。"""

import asyncio
import hashlib
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_fixtures import make_builtin_agent_library
from shikigen.app_config import AppConfig, McpConfig, ModelConfig, load_app_config
from shikigen.contracts.agents import AgentConfigurationUnavailable
from shikigen.contracts.runs import StorageConflict
from shikigen.persistence.agent_store import AgentLibrarySnapshot, AgentStore


def rename_agent(name):
  def replace_configuration(library):
    return library.model_copy(
      update={
        "agents": [
          library.agents[0].model_copy(update={"name": name}),
          *library.agents[1:],
        ]
      }
    )

  return replace_configuration


class AgentStoreTests(unittest.IsolatedAsyncioTestCase):
  def setUp(self):
    self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

  def make_store(self, *, use_file):
    config = AppConfig(
      model=ModelConfig(), mcp=McpConfig(), agent_library=make_builtin_agent_library()
    )
    if use_file:
      path = self.root / "config.json"
      path.write_text(config.model_dump_json(), encoding="utf-8")
      config = load_app_config(path)
    return config, AgentStore(config)

  async def test_read_and_saved_snapshots_do_not_expose_stored_mutable_lists(self):
    for use_file in (False, True):
      with self.subTest(use_file=use_file):
        _, store = self.make_store(use_file=use_file)
        snapshot = await store.read_snapshot()
        original = snapshot.library.model_dump()
        snapshot.library.agents[0].tools.clear()
        snapshot.library.agents.clear()
        self.assertEqual((await store.read_snapshot()).library.model_dump(), original)

        saved = await store.update_configuration(
          snapshot.version, rename_agent("已保存")
        )
        current = await store.read_snapshot()
        self.assertEqual(current, saved)
        self.assertEqual(current.library.agents[0].name, "已保存")
        saved.library.agents.clear()
        self.assertEqual((await store.read_snapshot()), current)

  async def test_same_version_writers_commit_once_and_preserve_other_groups(self):
    for use_file in (False, True):
      with self.subTest(use_file=use_file):
        config, store = self.make_store(use_file=use_file)
        other = AgentStore(config) if use_file else store
        if config.source_path is not None:
          document = json.loads(config.source_path.read_bytes())
          document["model"]["api_key"] = "${KEEP_LITERAL}"
          config.source_path.write_text(json.dumps(document), encoding="utf-8")
        original = await store.read_snapshot()
        results = await asyncio.gather(
          store.update_configuration(original.version, rename_agent("first")),
          other.update_configuration(original.version, rename_agent("second")),
          return_exceptions=True,
        )
        successes = [
          result for result in results if isinstance(result, AgentLibrarySnapshot)
        ]
        conflicts = [
          result for result in results if isinstance(result, StorageConflict)
        ]
        self.assertEqual(len(successes), 1, results)
        self.assertEqual(len(conflicts), 1, results)
        current = await store.read_snapshot()
        self.assertEqual(current, successes[0])
        if config.source_path is not None:
          content = config.source_path.read_bytes()
          self.assertEqual(current.version, hashlib.sha256(content).hexdigest())
          self.assertEqual(json.loads(content)["model"], document["model"])

  async def test_failed_transforms_leave_file_and_memory_configuration_unchanged(self):
    def raise_after_mutation(library):
      library.agents.clear()
      raise ValueError("rejected draft")

    def return_invalid_configuration(library):
      return library.model_copy(update={"agents": []})

    for use_file in (False, True):
      with self.subTest(use_file=use_file):
        _, store = self.make_store(use_file=use_file)
        original = await store.read_snapshot()
        for transform_configuration in (
          raise_after_mutation,
          return_invalid_configuration,
        ):
          with self.assertRaises(ValueError):
            await store.update_configuration(original.version, transform_configuration)
          self.assertEqual(await store.read_snapshot(), original)

  async def test_failed_atomic_replace_preserves_file_and_allows_retry(self):
    config, store = self.make_store(use_file=True)
    path = config.source_path
    assert path is not None
    original = path.read_bytes()
    snapshot = await store.read_snapshot()
    with patch(
      "shikigen.persistence.config_file.os.replace", side_effect=OSError("write failed")
    ):
      with self.assertRaises(AgentConfigurationUnavailable):
        await store.update_configuration(snapshot.version, rename_agent("未提交"))
    self.assertEqual(path.read_bytes(), original)
    self.assertEqual(list(self.root.iterdir()), [path])
    saved = await store.update_configuration(snapshot.version, rename_agent("重试成功"))
    self.assertEqual(saved.library.agents[0].name, "重试成功")
    self.assertEqual(saved, await store.read_snapshot())

  async def test_cancelled_caller_waits_for_started_atomic_commit(self):
    _, store = self.make_store(use_file=True)
    snapshot = await store.read_snapshot()
    entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    replace_file = os.replace

    def blocked_replace(source, target):
      loop.call_soon_threadsafe(entered.set)
      if not release.wait(5):
        raise TimeoutError("atomic commit was not released")
      return replace_file(source, target)

    with patch(
      "shikigen.persistence.config_file.os.replace", side_effect=blocked_replace
    ):
      update_task = asyncio.create_task(
        store.update_configuration(snapshot.version, rename_agent("取消后仍完成提交"))
      )
      try:
        await asyncio.wait_for(entered.wait(), 3)
        update_task.cancel()
        await asyncio.sleep(0)
        self.assertFalse(update_task.done())
      finally:
        release.set()
        await asyncio.wait_for(asyncio.gather(update_task, return_exceptions=True), 3)
    self.assertTrue(update_task.cancelled())
    current = await store.read_snapshot()
    self.assertEqual(current.library.agents[0].name, "取消后仍完成提交")
    self.assertNotEqual(current.version, snapshot.version)

  async def test_missing_and_invalid_file_reads_never_initialize_configuration(self):
    config, store = self.make_store(use_file=True)
    path = config.source_path
    assert path is not None
    for content in (b"[]", b"{", b'{"agent_library": null}', b"\xff"):
      with self.subTest(content=content):
        path.write_bytes(content)
        with self.assertRaises(AgentConfigurationUnavailable):
          await store.read_snapshot()
        self.assertEqual(path.read_bytes(), content)
    path.unlink()
    with self.assertRaises(AgentConfigurationUnavailable):
      await store.read_snapshot()
    self.assertFalse(path.exists())
