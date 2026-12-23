import asyncio
import unittest

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from shikigen.callback_handler import TokenTracker
from shikigen.core.context import AgentRunContext
from shikigen.core.loop import run_agent_loop
from shikigen.core.run_manager import RunRecord, RunStatus
from shikigen.core.stream import Stream


class AsyncItems:
  def __init__(self, *items):
    self.items = items

  def __aiter__(self):
    async def iterate():
      for item in self.items:
        yield item

    return iterate()


class BlockingItems:
  def __aiter__(self):
    async def iterate():
      await asyncio.Event().wait()
      yield None

    return iterate()


class ToolCall:
  tool_name = "add"
  input = {"a": 1, "b": 2}

  def __init__(self):
    self.output = None

  @property
  def output_deltas(self):
    async def deltas():
      yield "3"
      self.output = 3

    return deltas()


class Message:
  message_id = "answer"
  text = AsyncItems("你", "好")


def protocol(method, data, namespace=None):
  return {"method": method, "params": {"namespace": namespace or [], "data": data}}


class EventStream:
  def __init__(self):
    self.values = AsyncItems({"messages": [HumanMessage(content="hello")]})
    self.messages = AsyncItems()
    self.tool_calls = AsyncItems(ToolCall())

  def __aiter__(self):
    async def events():
      async for message in self.messages:
        yield protocol(
          "messages",
          [{"event": "message-start", "role": "ai", "id": message.message_id}, {}],
        )
        async for text in message.text:
          yield protocol(
            "messages",
            [
              {
                "event": "content-block-delta",
                "delta": {"type": "text-delta", "text": text},
              },
              {},
            ],
          )
        yield protocol("messages", [{"event": "message-finish"}, {}])
      async for call in self.tool_calls:
        async for _ in call.output_deltas:
          pass
        yield protocol(
          "values",
          {
            "messages": [
              AIMessage(
                id="call-message",
                content="",
                tool_calls=[{"id": "call", "name": call.tool_name, "args": call.input}],
              ),
              ToolMessage(
                tool_call_id="call", content=str(call.output), name=call.tool_name
              ),
            ]
          },
        )

    return events()

  async def __aenter__(self):
    return self

  async def __aexit__(self, exc_type, exc_value, traceback):
    return False


class BlockingEventStream(EventStream):
  def __init__(self):
    self.values = BlockingItems()
    self.messages = BlockingItems()
    self.tool_calls = BlockingItems()


class MessageEventStream(EventStream):
  def __init__(self):
    self.values = AsyncItems()
    self.messages = AsyncItems(Message())
    self.tool_calls = AsyncItems()


class LateFailingEventStream(EventStream):
  async def __aexit__(self, exc_type, exc_value, traceback):
    raise RuntimeError("late failure")


class Agent:
  def __init__(self):
    self.config = None
    self.context = None
    self.graph_input = None

  async def astream_events(self, graph_input, **_kwargs):
    self.graph_input = graph_input
    self.config = _kwargs.get("config")
    self.context = _kwargs.get("context")
    return EventStream()


class BlockingAgent:
  async def astream_events(self, *_args, **_kwargs):
    return BlockingEventStream()


class MessageAgent:
  async def astream_events(self, *_args, **_kwargs):
    return MessageEventStream()


class FailingAgent:
  async def astream_events(self, *_args, **_kwargs):
    raise ValueError("stream setup failed")


class LateFailingAgent:
  async def astream_events(self, *_args, **_kwargs):
    return LateFailingEventStream()


class RunAgentLoopTests(unittest.IsolatedAsyncioTestCase):
  async def test_chat_commands_are_scoped_to_the_invocation(self):
    agent = Agent()
    for text, args in [
      (" /compact  重点保留 {审批} ", "重点保留 {审批}"),
      ("/compact", ""),
      ("/compactly", None),
      ("解释一下 /compact", None),
      ("/unknown", None),
    ]:
      with self.subTest(text=text):
        message = HumanMessage(content=text)
        await run_agent_loop(
          agent, message, record=RunRecord(run_id=text, thread_id="t", stream=Stream())
        )
        if args is None:
          self.assertEqual(agent.graph_input, {"messages": [message]})
          self.assertIsNone(agent.context.command)
        else:
          self.assertEqual(agent.graph_input, {"messages": []})
          self.assertEqual(agent.context.command.name, "compact")
          self.assertEqual(agent.context.command.args, args)

  async def test_publishes_message_chunks_and_completion(self):
    stream = Stream()
    record = RunRecord(run_id="run-1", thread_id="thread-1", stream=stream)

    await run_agent_loop(
      MessageAgent(),
      HumanMessage(content="hello"),
      record=record,
    )

    events = [event async for event in stream.subscribe()]
    message_events = [event for event in events if event.event == "message"]
    self.assertEqual(
      [event.data for event in message_events],
      [
        {"text": "你", "done": False, "message_id": "answer"},
        {"text": "好", "done": False, "message_id": "answer"},
        {"text": "", "done": True, "message_id": "answer"},
      ],
    )

  async def test_attaches_tracker_and_publishes_zero_usage(self):
    stream = Stream()
    agent = Agent()
    tracker = TokenTracker()

    await run_agent_loop(
      agent,
      HumanMessage(content="hello"),
      record=RunRecord(run_id="run-1", thread_id="thread-1", stream=stream),
      token_tracker=tracker,
    )

    assert agent.config is not None
    self.assertEqual(agent.config["callbacks"], [tracker])
    self.assertEqual(
      agent.context,
      AgentRunContext(thread_id="thread-1", run_id="run-1"),
    )
    events = [event async for event in stream.subscribe()]
    usage_events = [event for event in events if event.event == "usage"]
    self.assertEqual(
      usage_events[0].data,
      {
        "total_input": 0,
        "total_output": 0,
        "total_tokens": 0,
        "calls": 0,
        "by_model": {},
      },
    )

  async def test_publishes_one_complete_event_for_each_tool_call(self):
    stream = Stream()
    record = RunRecord(run_id="run-1", thread_id="thread-1", stream=stream)

    await run_agent_loop(
      Agent(),
      HumanMessage(content="hello"),
      record=record,
    )

    events = [event async for event in stream.subscribe()]
    tool_events = [event for event in events if event.event == "tool_call"]
    status_events = [event for event in events if event.event == "status"]

    self.assertEqual(len(tool_events), 1)
    self.assertEqual(
      tool_events[0].data,
      {
        "name": "add",
        "input": {"a": 1, "b": 2},
        "message_id": "tool-result:call",
        "tool_call_id": "call",
        "output": {
          "type": "tool",
          "message_id": "tool-result:call",
          "tool_call_id": "call",
          "content": "3",
          "name": "add",
          "status": "success",
        },
      },
    )
    self.assertEqual(status_events[-1].data, {"status": "completed"})
    self.assertEqual(record.status, RunStatus.COMPLETED)

  async def test_cancels_consumption_when_abort_signal_wins(self):
    stream = Stream()
    abort_event = asyncio.Event()
    abort_event.set()
    record = RunRecord(
      run_id="run-1",
      thread_id="thread-1",
      stream=stream,
      abort_event=abort_event,
    )

    await run_agent_loop(
      BlockingAgent(),
      HumanMessage(content="hello"),
      record=record,
    )

    events = [event async for event in stream.subscribe()]
    status_events = [event for event in events if event.event == "status"]
    self.assertEqual(status_events[-1].data, {"status": "cancelled"})
    self.assertEqual(record.status, RunStatus.CANCELLED)

  async def test_external_task_cancellation_commits_cancelled(self):
    stream = Stream()
    record = RunRecord(run_id="run-1", thread_id="thread-1", stream=stream)
    task = asyncio.create_task(
      run_agent_loop(
        BlockingAgent(),
        HumanMessage(content="hello"),
        record=record,
      )
    )

    while record.status is RunStatus.PENDING:
      await asyncio.sleep(0)
    task.cancel()

    with self.assertRaises(asyncio.CancelledError):
      await task

    events = [event async for event in stream.subscribe()]
    self.assertEqual(record.status, RunStatus.CANCELLED)
    self.assertEqual(events[-1].data, {"status": "cancelled"})

  async def test_preserves_errors_raised_before_consumption_starts(self):
    stream = Stream()
    record = RunRecord(run_id="run-1", thread_id="thread-1", stream=stream)

    with self.assertRaisesRegex(ValueError, "stream setup failed"):
      await run_agent_loop(
        FailingAgent(),
        HumanMessage(content="hello"),
        record=record,
      )

    events = [event async for event in stream.subscribe()]
    error_events = [event for event in events if event.event == "error"]
    self.assertEqual(len(error_events), 1)
    self.assertEqual(events[-1].event, "error")
    self.assertEqual(events[-1].data, {"message": "stream setup failed"})
    self.assertEqual(record.status, RunStatus.ERROR)

  async def test_does_not_commit_completed_before_stream_context_exits(self):
    stream = Stream()
    record = RunRecord(run_id="run-1", thread_id="thread-1", stream=stream)

    with self.assertRaisesRegex(RuntimeError, "late failure"):
      await run_agent_loop(
        LateFailingAgent(),
        HumanMessage(content="hello"),
        record=record,
      )

    events = [event async for event in stream.subscribe()]
    self.assertEqual(record.status, RunStatus.ERROR)
    self.assertEqual([event.event for event in events].count("status"), 0)
    self.assertEqual(events[-1].data, {"message": "late failure"})
