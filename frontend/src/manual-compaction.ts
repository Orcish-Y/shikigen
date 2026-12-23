import type { ConversationView } from './conversation-state.ts';
import type { ConversationMessage } from './run-projection.ts';

export type CompactionView = Pick<ConversationView,
  'messages' | 'run' | 'runStatuses' | 'events' | 'observation' | 'verified'
> & Partial<Pick<ConversationView, 'sendFailure' | 'observationFailure'>>;

export function isCompactCommand(text: unknown): boolean {
  return typeof text === 'string' && /^\/compact(?:\s|$)/u.test(text.trim());
}

export function isCompactEntry(message: ConversationMessage | undefined) {
  return message?.content.type === 'human' && isCompactCommand(message.content.content);
}

export function latestCompactRunId(view: CompactionView) {
  const lastMessage = view.messages.at(-1);
  return lastMessage && lastMessage.run_id === view.run?.run_id && isCompactEntry(lastMessage) ? lastMessage.run_id : null;
}

export function compactCommandNotice(view: CompactionView | null, message: string) {
  if (!isCompactCommand(message)) return null;
  if (!view) return '暂无历史可压缩';
  const runId = latestCompactRunId(view);
  return runId && manualCompactionResult(view, runId).isSaved ? '当前上下文已压缩' : null;
}

export function manualCompactionResult(view: CompactionView, runId: string) {
  const isCurrentRun = view.run?.run_id === runId;
  const status = view.runStatuses[runId];
  const events = view.events[runId];
  const result = events?.filter(event => event.category === 'compaction').at(-1);
  if (status === 'cancelled') return {label:'已取消压缩'};
  if (isCurrentRun && [view.sendFailure, view.observationFailure].some(failure =>
    failure?.code === 'run_checkpoint_inconsistent' || failure?.code === 'run_event_inconsistent')) {
    return {label:'压缩结果保存异常'};
  }
  if (status === 'error' || result?.event_type === 'failed') {
    const reason = result?.event_type === 'failed' ? result.payload.reason : isCurrentRun && view.run?.error;
    return {label:reason ? `压缩失败 · ${reason}` : '压缩失败'};
  }
  if (isCurrentRun && (view.observation === 'failed' || view.observation === 'retry_wait')) {
    return {label:'压缩结果待确认'};
  }
  if (status !== 'completed' || (isCurrentRun && (!view.verified || view.observation !== 'closed'))) {
    return {label:result?.event_type === 'completed' ? '摘要已生成，正在保存' : '正在压缩上下文'};
  }
  if (result?.event_type === 'completed') {
    return {isSaved:true, label:`已压缩 · ${result.payload.tokens_before} → ${result.payload.tokens_after} token`};
  }
  if (result?.event_type === 'unchanged') return {label:`未压缩 · ${result.payload.reason}`};
  return {label:events ? '暂无历史可压缩' : '压缩结果待确认'};
}
