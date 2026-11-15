"""事件、完整消息的校验、幂等写入与查询。

insert_fact、event_by_key、read_events 供 runtime 在持锁事务中调用，
这些底层方法不自行加锁或提交。
"""

import json
from typing import Any

import aiosqlite

from shikigen.contracts.messages import message_identity, normalize_message
from shikigen.contracts.runs import (
  CommittedEvent,
  EventWriteResult,
  MessageConflict,
  RunNotFound,
  RunStatus,
  ThreadMessage,
)
from shikigen.persistence.database import Database, _now, integrity_error


class EventStore:
  def __init__(self, database: Database):
    self._db = database

  async def allocate_sequence(self, thread_id: str) -> int:
    """调用方持有写事务；预留序号不是历史提交游标。"""
    cursor = await self._db.connection.execute(
      "INSERT INTO thread_sequences(thread_id, value) VALUES (?, 1) "
      "ON CONFLICT(thread_id) DO UPDATE SET value = value + 1 RETURNING value",
      (thread_id,),
    )
    row = await cursor.fetchone()
    assert row is not None
    return row[0]

  async def reserved_sequence(
    self, thread_id: str, run_id: str, event_key: str | None
  ) -> int | None:
    cursor = await self._db.connection.execute(
      "SELECT run_id, seq FROM message_sequences WHERE thread_id = ? AND event_key = ?",
      (thread_id, event_key),
    )
    row = await cursor.fetchone()
    if row is None:
      return None
    if row["run_id"] != run_id:
      raise MessageConflict("Message reservation belongs to another run")
    return row["seq"]

  async def reserve_message_sequence(
    self, *, thread_id: str, run_id: str, message_id: str
  ) -> int:
    normalize_message(
      {"type": "ai", "message_id": message_id, "content": "", "tool_calls": []}
    )
    event_key = f"ai:{message_id}"
    async with self._db.lock:
      try:
        await self._db.connection.execute("BEGIN IMMEDIATE")
        if not await self._run_exists(run_id, thread_id):
          raise RunNotFound("Run not found")
        if await self.message_by_key(thread_id, event_key) is not None:
          raise MessageConflict("Delta received after complete message was committed")
        seq = await self.reserved_sequence(thread_id, run_id, event_key)
        if seq is None:
          seq = await self.allocate_sequence(thread_id)
          await self._db.connection.execute(
            "INSERT INTO message_sequences(thread_id, run_id, event_key, seq) "
            "VALUES (?, ?, ?, ?)",
            (thread_id, run_id, event_key, seq),
          )
        await self._db.connection.commit()
        return seq
      except BaseException:
        await self._db.connection.rollback()
        raise

  # todo 为什么有个 insert_fact 还有 append_event，又什么差别
  async def insert_fact(
    self,
    thread_id: str,
    run_id: str,
    event_type: str,
    category: str,
    event_key: str,
    content: Any,
  ) -> None:
    """仅在持有写锁和事务时调用；不自行提交。"""
    seq = None
    if category == "message":
      content = normalize_message(content)
      if (event_type, event_key) != message_identity(content):
        raise ValueError("Message type and identity must agree")
      seq = await self.reserved_sequence(thread_id, run_id, event_key)
    if seq is None:
      seq = await self.allocate_sequence(thread_id)
    await self._db.connection.execute(
      """
      INSERT INTO run_events(
        thread_id, run_id, seq, event_type, category, event_key,
        content_json, metadata_json, created_at
      )
      VALUES (?, ?, ?, ?, ?, ?, ?, '{}', ?)
      """,
      (
        thread_id,
        run_id,
        seq,
        event_type,
        category,
        event_key,
        self._json(content),
        _now(),
      ),
    )

  async def append_event(
    self,
    *,
    thread_id: str,
    run_id: str,
    event_type: str,
    category: str,
    content: Any,
    metadata: dict[str, Any] | None = None,
    event_key: str | None = None,
  ) -> int:
    """返回已提交事件的序号；所有消息仍经过统一校验。"""
    result = await self.append_committed_event(
      thread_id=thread_id,
      run_id=run_id,
      event_type=event_type,
      category=category,
      content=content,
      metadata=metadata,
      event_key=event_key,
    )
    return result.event["seq"]

  async def append_message(
    self,
    *,
    thread_id: str,
    run_id: str,
    content: dict[str, Any],
    metadata: dict[str, Any] | None = None,
  ) -> EventWriteResult:
    """按完整消息身份保存或返回原事实，不覆盖冲突内容。"""
    event_type, event_key = self.message_identity(content)
    return await self.append_committed_event(
      thread_id=thread_id,
      run_id=run_id,
      event_type=event_type,
      category="message",
      content=content,
      metadata=metadata,
      event_key=event_key,
    )

  async def append_committed_event(
    self,
    *,
    thread_id: str,
    run_id: str,
    event_type: str,
    category: str,
    content: Any,
    metadata: dict[str, Any] | None = None,
    event_key: str | None = None,
  ) -> EventWriteResult:
    """返回提交后的完整事件；生命周期仅由创建／结算事务写入。"""
    if category in ("lifecycle", "approval") or event_type.startswith(
      ("run_", "approval_")
    ):
      raise ValueError("Lifecycle and approval events require a run transaction")
    async with self._db.lock:
      try:
        await self._db.connection.execute("BEGIN IMMEDIATE")
        if category == "message" or event_type.endswith("_message"):
          expected_type, expected_key = message_identity(content)
          if (category, event_type, event_key) != (
            "message",
            expected_type,
            expected_key,
          ):
            raise ValueError("Message type, category and identity must agree")
          write_result = await self.write_message_in_transaction(
            thread_id=thread_id, run_id=run_id, message=content, metadata=metadata
          )
        else:
          write_result = await self._write_event_in_transaction(
            thread_id=thread_id,
            run_id=run_id,
            event_type=event_type,
            category=category,
            content=content,
            metadata=metadata,
            event_key=event_key,
          )
        await self._db.connection.commit()
        return write_result
      except aiosqlite.IntegrityError as error:
        await self._db.connection.rollback()
        raise integrity_error(error) from error
      except BaseException:
        await self._db.connection.rollback()
        raise

  async def write_message_in_transaction(
    self,
    *,
    thread_id: str,
    run_id: str,
    message: dict[str, Any],
    metadata: dict[str, Any] | None = None,
  ) -> EventWriteResult:
    """统一写入规范消息；调用方持有事务，本方法不加锁、提交或广播。"""
    message = normalize_message(message)
    event_type, event_key = message_identity(message)
    return await self._write_event_in_transaction(
      thread_id=thread_id,
      run_id=run_id,
      event_type=event_type,
      category="message",
      content=message,
      metadata=metadata,
      event_key=event_key,
    )

  async def _write_event_in_transaction(
    self,
    *,
    thread_id: str,
    run_id: str,
    event_type: str,
    category: str,
    content: Any,
    metadata: dict[str, Any] | None,
    event_key: str | None,
  ) -> EventWriteResult:
    """事务内校验、幂等检查与写入；不改变调用方事务的生命周期。"""
    if category == "message" or event_type.endswith("_message"):
      content = normalize_message(content)
      expected_type, expected_key = self.message_identity(content)
      if (category, event_type, event_key) != ("message", expected_type, expected_key):
        raise ValueError("Message type, category and identity must agree")
    if metadata is not None and not isinstance(metadata, dict):
      raise ValueError("Event metadata must be an object")
    # 严格序列化，不把任意对象静默转换成字符串。
    content_json = self._json(content)
    metadata_json = self._json(metadata if metadata is not None else {})
    if not await self._run_exists(run_id, thread_id):
      raise RunNotFound("Run not found")
    existing_event = (
      await self.message_by_key(thread_id, event_key)
      if category == "message"
      else await self.event_by_key(thread_id, run_id, event_key)
    )
    if existing_event is not None:
      if (
        existing_event["event_type"] != event_type
        or existing_event["category"] != category
        or self._json(
          normalize_message(existing_event["content"])
          if category == "message"
          else existing_event["content"]
        )
        != content_json
        or self._json(existing_event["metadata"]) != metadata_json
      ):
        raise MessageConflict("Event identity already has different content")
      write_result = EventWriteResult(existing_event, inserted=False)
    else:
      seq = (
        await self.reserved_sequence(thread_id, run_id, event_key)
        if category == "message"
        else None
      )
      if seq is None:
        seq = await self.allocate_sequence(thread_id)
      cursor = await self._db.connection.execute(
        """INSERT INTO run_events(
          thread_id, run_id, seq, event_type, category, event_key,
          content_json, metadata_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING *""",
        (
          thread_id,
          run_id,
          seq,
          event_type,
          category,
          event_key,
          content_json,
          metadata_json,
          _now(),
        ),
      )
      rows = list(await cursor.fetchall())
      write_result = EventWriteResult(self._decode_event(rows[0]), inserted=True)
    return write_result

  @staticmethod
  def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)

  message_identity = staticmethod(message_identity)

  async def message_by_key(
    self, thread_id: str, event_key: str | None
  ) -> CommittedEvent | None:
    cursor = await self._db.connection.execute(
      "SELECT * FROM run_events WHERE thread_id = ? "
      "AND category = 'message' AND event_key = ?",
      (thread_id, event_key),
    )
    row = await cursor.fetchone()
    return self._decode_event(row) if row is not None else None

  async def get_message(self, thread_id: str, event_key: str) -> CommittedEvent | None:
    async with self._db.lock:
      return await self.message_by_key(thread_id, event_key)

  async def event_by_key(
    self,
    thread_id: str,
    run_id: str,
    event_key: str | None,
  ) -> CommittedEvent | None:
    cursor = await self._db.connection.execute(
      "SELECT * FROM run_events WHERE thread_id = ? AND run_id = ? AND event_key = ?",
      (thread_id, run_id, event_key),
    )
    row = await cursor.fetchone()
    return self._decode_event(row) if row is not None else None

  async def read_events(self, thread_id: str, run_id: str) -> list[CommittedEvent]:
    cursor = await self._db.connection.execute(
      "SELECT * FROM run_events WHERE thread_id = ? AND run_id = ? ORDER BY seq",
      (thread_id, run_id),
    )
    return [self._decode_event(row) for row in await cursor.fetchall()]

  async def list_messages_by_run(
    self,
    thread_id: str,
    run_id: str,
  ) -> list[CommittedEvent] | None:
    async with self._db.lock:
      return await self._list_messages_by_run(thread_id, run_id)

  async def _list_messages_by_run(
    self,
    thread_id: str,
    run_id: str,
  ) -> list[CommittedEvent] | None:
    # 先验证组合归属，从而区分“run 不存在”和“run 存在但还没有消息”。
    run_cursor = await self._db.connection.execute(
      "SELECT 1 FROM runs WHERE id = ? AND thread_id = ?",
      (run_id, thread_id),
    )
    if await run_cursor.fetchone() is None:
      return None

    cursor = await self._db.connection.execute(
      """
      SELECT id, thread_id, run_id, seq, event_type, category, event_key,
             content_json, metadata_json, created_at
      FROM run_events
      WHERE thread_id = ? AND run_id = ? AND category = 'message'
      ORDER BY seq ASC
      """,
      (thread_id, run_id),
    )
    rows = await cursor.fetchall()
    return [self._decode_event(row) for row in rows]

  async def list_thread_history(self, thread_id: str) -> list[ThreadMessage]:
    # 单条 JOIN 在同一读取快照中投影状态，避免逐消息读取时状态变化。
    async with self._db.lock:
      async with self._db.connection.execute(
        """SELECT e.*, r.status AS run_status
        FROM run_events e LEFT JOIN runs r
          ON r.id = e.run_id AND r.thread_id = e.thread_id
        WHERE e.thread_id = ? AND e.category = 'message'
        ORDER BY e.seq ASC""",
        (thread_id,),
      ) as cursor:
        return [
          ThreadMessage(
            **self._decode_event(row), run_status=RunStatus(row["run_status"])
          )
          for row in await cursor.fetchall()
        ]

  async def list_thread_messages(self, thread_id: str) -> list[CommittedEvent]:
    async with self._db.lock:
      return await self.read_thread_messages(thread_id)

  async def read_thread_messages(self, thread_id: str) -> list[CommittedEvent]:
    """事务内读取会话消息，调用方持有数据库锁。"""
    cursor = await self._db.connection.execute(
      """
      SELECT id, thread_id, run_id, seq, event_type, category, event_key,
             content_json, metadata_json, created_at
      FROM run_events
      WHERE thread_id = ? AND category = 'message'
      ORDER BY seq ASC
      """,
      (thread_id,),
    )
    return [self._decode_event(row) for row in await cursor.fetchall()]

  async def list_run_events(self, thread_id: str, run_id: str) -> list[CommittedEvent]:
    async with self._db.lock:
      if not await self._run_exists(run_id, thread_id):
        raise RunNotFound("Run not found")
      cursor = await self._db.connection.execute(
        """SELECT * FROM run_events WHERE thread_id = ? AND run_id = ?
        ORDER BY seq""",
        (thread_id, run_id),
      )
      return [self._decode_event(row) for row in await cursor.fetchall()]

  @staticmethod
  def _decode_event(row: aiosqlite.Row) -> CommittedEvent:
    return CommittedEvent(
      id=row["id"],
      thread_id=row["thread_id"],
      run_id=row["run_id"],
      seq=row["seq"],
      event_type=row["event_type"],
      category=row["category"],
      event_key=row["event_key"],
      content=json.loads(row["content_json"]),
      metadata=json.loads(row["metadata_json"]),
      created_at=row["created_at"],
    )

  async def _run_exists(self, run_id: str, thread_id: str) -> bool:
    cursor = await self._db.connection.execute(
      "SELECT 1 FROM runs WHERE id = ? AND thread_id = ?", (run_id, thread_id)
    )
    return await cursor.fetchone() is not None
