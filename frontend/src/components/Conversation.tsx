import { useImperativeHandle, useLayoutEffect, useRef, useState, type Ref, type ReactNode } from "react";
import * as stylex from '@stylexjs/stylex';
import type {StyleXStyles} from '@stylexjs/stylex';
import { composerEnter } from '../composer-keyboard';
import { isCompactEntry, manualCompactionResult, type CompactionView } from '../manual-compaction';
import type { RunStatus } from '../backend-client';
import {
  ArrowUp,
  ArrowDown,
  ChatCircle,
} from "@phosphor-icons/react";
import type { Session } from "../data/demo";
import { MessageBody, type ContentView } from './MessageBody';
import { ContentBlock } from './ContentViewer';
import { toolRows } from '../tool-records';
import { ToolCard } from './ToolCard';
import { ToolCardPreferences } from '../tool-card-preferences';
import { ChatReadingPositions } from '../chat-reading-position';
import { useChatReading } from '../useChatReading';
import { ApprovalCard } from './ApprovalCard';
import type { ApprovalChoice, ApprovalDraft, ApprovalRecord } from '../approval-decisions';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { Message, MessageContent } from '@/components/ai-elements/message';
import {theme} from '../theme.stylex';

const styles = stylex.create({
  composerActions: {display:'flex', alignItems:'center', gap:8},
  readingControls: {
    position: 'absolute', right: 24, bottom: 4, zIndex: 2,
    display: 'flex', justifyContent: 'flex-end', alignItems: 'center', gap: 8,
    fontSize: 12, color: theme['--muted'],
  },
  readingNotice: {paddingBlock: 4, paddingInline: 8, borderRadius: 4, backgroundColor: theme['--canvas']},
});

export interface ApprovalTimeline {
  records:ApprovalRecord[]; draft:ApprovalDraft | null; currentIdentity:string | null; acceptedIdentity:string | null; isPending:boolean;
  activeRunId:string | null; canVerify:boolean;
  canEdit:(identity:string) => boolean; canSubmit:(identity:string) => boolean;
  onChoose:(identity:string, interruptId:string, index:number, choice:Partial<ApprovalChoice>) => void;
  onSubmit:(identity:string) => void; onVerify?:() => void;
}

export interface ConversationActions { rememberReadingPosition:() => void; locateApproval:() => void }

export function Conversation({
  session,
  compactionView,
  agentIdentity,
  emptyState,
  onSuggestion,
  preview = false,
  readState = "ready",
  onView,
  toolPreferences,
  readingPositions,
  readingControlsXstyle,
  factsReady = readState === 'ready',
  visible = true,
  acceptedSendId = null,
  approvalStatus,
  approvalIdentity,
  onCancel,
  canCancel = false,
  approvals,
  ref,
}: {
  session: Session;
  compactionView?: CompactionView;
  agentIdentity?:{name:string;icon:string|null};
  emptyState?:ReactNode;
  onSuggestion: (text: string) => void;
  preview?: boolean;
  readState?: "idle" | "loading" | "ready" | "error";
  onView:(view:ContentView) => void;
  toolPreferences?:ToolCardPreferences;
  readingPositions?:ChatReadingPositions;
  readingControlsXstyle?:StyleXStyles;
  factsReady?:boolean;
  visible?:boolean;
  acceptedSendId?:string | null;
  approvalStatus?:string | null;
  approvalIdentity?:string;
  onCancel?:() => void;
  canCancel?:boolean;
  approvals?:ApprovalTimeline;
  ref?:Ref<ConversationActions>;
}) {
  const displayAgent=agentIdentity??session.agent;
  const [localPreferences] = useState(() => new ToolCardPreferences());
  const [localReading] = useState(() => new ChatReadingPositions());
  const reading = useChatReading(session, readingPositions ?? localReading, factsReady, visible, acceptedSendId);
  const readingControlsStyles = stylex.props(styles.readingControls, readingControlsXstyle);
  const rows = [
    ...toolRows(session).map((row, index)=>({kind:'message' as const, seq:row.message.record?.seq ?? index, row})),
    ...(approvals?.records ?? []).map(record=>({kind:'approval' as const, seq:record.seq, record})),
  ].sort((left, right)=>left.seq-right.seq);
  const hasCurrentCard = approvals?.records.some(record=>record.identity === approvals.currentIdentity && !record.resolution);
  useImperativeHandle(ref, () => ({rememberReadingPosition:reading.remember, locateApproval:() => {
    const target = reading.timeline.current?.querySelector<HTMLElement>('#current-approval-status');
    if (target) reading.locate(target);
  }}));
  return (
    <div className="conversation-timeline">
    <div className="timeline" key={session.id} ref={reading.timeline} tabIndex={0} aria-label="聊天消息">
      <div className="message-container">
        {session.agent?.is_deleted && <p className="business-notice" role="status">所属智能体已删除，历史仍可阅读，无法继续发送。</p>}
        {(readState === "loading" || readState === "idle") && <p className="timeline-caption" role="status">正在读取会话历史…</p>}
        {readState === "error" && <p className="business-notice" role="alert">会话历史读取失败，请刷新重试。已有记录已保留。</p>}
        {rows.length ? (
          <>
            {preview && <div className="timeline-caption">示例对话 · 仅用于布局预览</div>}
            {rows.map(entry => {
              if (entry.kind === 'approval') {
                const record = entry.record;
                const isCurrent = record.identity === approvals?.currentIdentity;
                return <ApprovalCard key={`approval:${record.runId}:${record.seq}`} record={record}
                  isCurrent={isCurrent} draft={isCurrent ? approvals!.draft : null}
                  canEdit={Boolean(isCurrent && approvals?.canEdit(record.identity))}
                  canSubmit={Boolean(isCurrent && approvals?.canSubmit(record.identity))}
                  canCancel={isCurrent && canCancel} isPending={Boolean(isCurrent && approvals?.isPending)}
                  isAccepted={record.identity === approvals?.acceptedIdentity}
                  isActiveRun={record.runId === approvals?.activeRunId}
                  canVerify={record.runId === approvals?.activeRunId && approvals.canVerify}
                  hasEnded={['completed','cancelled','error'].includes(session.runStatuses?.[record.runId] ?? '')}
                  onChoose={approvals!.onChoose} onSubmit={approvals!.onSubmit} onVerify={approvals!.onVerify}
                  onCancel={()=>onCancel?.()} onView={onView} />;
              }
              const {message, tools} = entry.row;
              return (
              <Message from={message.role} key={message.id} data-reading-anchor={`message:${message.id}`}>
                <div
                  className={`avatar ${message.role === "assistant" ? "agent-avatar" : ""}`}
                >
                  {message.role === "user" ? (
                    "ME"
                  ) : message.role === 'assistant' && displayAgent?.icon ? displayAgent.icon : (
                    <img src="/logo.svg" alt="" />
                  )}
                </div>
                <MessageContent className="message-body">
                  <div className="message-heading">
                    <strong>
                      {message.role === "user"
                        ? "Local Developer"
                        : message.role === 'tool' ? '工具结果' : displayAgent?.name ?? "shikigen Agent"}
                    </strong>
                    {preview && message.role === "assistant" && (
                      <span className="badge">示例</span>
                    )}
                    {compactionView && message.record && isCompactEntry(message.record) && (
                      <span role="status" className="badge">
                        {manualCompactionResult(compactionView, message.record.run_id).label}
                      </span>
                    )}
                    {message.preview && <span className="badge">{['cancelled','completed','error'].includes(session.runStatuses?.[message.record?.run_id ?? ''] ?? '')
                      ? '预览 · 尚未读取保存事实' : '生成中 · 尚未保存'}</span>}
                    {!message.preview && message.record?.content.type === 'ai'
                      && ['cancelled','error'].includes(message.record.content.generation_status ?? '')
                      && <span className={`badge generation-${message.record.content.generation_status}`}>{message.record.content.generation_status === 'error' ? '因失败中止' : '因取消中止'}</span>}
                  </div>
                  {message.role !== 'tool' && <MessageBody role={message.role} content={message.content ?? message.text}
                    identity={`${session.id}:${message.id}`} preview={message.preview}
                    generating={message.preview && !['cancelled','completed','error'].includes(session.runStatuses?.[message.record?.run_id ?? ''] ?? '')} onView={onView} />}
                  {tools.map(record => <ToolCard key={record.identity} record={record} preferences={toolPreferences ?? localPreferences} onView={onView} />)}
                  {message.code && <ContentBlock title={`${message.code.filename} · ${message.code.language}`}
                    text={message.code.content} onView={onView} />}
                </MessageContent>
              </Message>
              );
            })}
          </>
        ) : readState === "ready" ? emptyState ?? (
          <div className="empty-conversation">
            <img src="/logo.svg" alt="" />
            <h2>从一个想法开始</h2>
            <p>向 shikigen 描述你想完成的任务。</p>
            <div className="suggestions">
              {[
                "解释当前项目的目录结构",
                "搜索项目中的工具注册逻辑",
                "总结一个指定网页的内容",
              ].map((text) => (
                <button key={text} onClick={() => onSuggestion(text)}>
                  <ChatCircle size={17} />
                  {text}
                </button>
              ))}
            </div>
          </div>
        ) : null}
        {approvalStatus && !hasCurrentCard && <section id="current-approval-status" data-reading-anchor={`approval:${approvalIdentity}`}
          tabIndex={-1} className="business-notice" aria-label="当前审批">
          <p role="status">{approvalStatus}</p>
          {approvals?.onVerify && <button className="secondary-button" disabled={!approvals.canVerify} onClick={approvals.onVerify}>重新核实审批</button>}
          <button className="secondary-button" disabled={!canCancel} onClick={onCancel}>取消运行</button>
        </section>}
      </div>
    </div>
    {!reading.following && <div {...readingControlsStyles}
      className={`reading-controls ${readingControlsStyles.className}`}>
      {reading.hasNewContent && <span {...stylex.props(styles.readingNotice)} role="status">有新内容</span>}
      <button className="secondary-button" onClick={reading.scrollToLatest}><ArrowDown size={15} />回到底部</button>
    </div>}
    </div>
  );
}

export function Composer({
  backendReady,
  draft,
  onChange,
  onCommands,
  shortcut,
  canSend = false,
  sending = false,
  onSend,
  onCompact,
  hasConversation = true,
  runStatus,
  onApproval,
  storageIssue,
  sendUnknown = false,
  onCancel,
  canCancel = false,
  writePending = false,
  retentionHint,
  inputId = "message-draft",
  inputPlaceholder,
  isInputDisabled = false,
}: {
  inputId?:string;
  retentionHint?:string;
  inputPlaceholder?:string;
  isInputDisabled?:boolean;
  backendReady: boolean;
  draft: string;
  onChange: (text: string) => void;
  onCommands?: () => void;
  shortcut: string;
  canSend?: boolean;
  sending?: boolean;
  onSend: () => void;
  onCompact?: () => void;
  hasConversation?: boolean;
  runStatus?: RunStatus;
  onApproval?: () => void;
  storageIssue?: string | null;
  sendUnknown?: boolean;
  onCancel?:() => void;
  canCancel?:boolean;
  writePending?:boolean;
}) {
  const feedbackId=`${inputId}-feedback`;
  const composition = useRef({active:false, endedAt:-Infinity});
  const textarea = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const input = textarea.current;
    if (!input) return;
    function resizeDraft() {
      input!.style.height = '48px';
      const height = Math.min(180, Math.max(48, input!.scrollHeight));
      input!.style.height = `${height}px`;
      input!.style.overflowY = input!.scrollHeight > height ? 'auto' : 'hidden';
    }
    resizeDraft();
    // Width changes can change wrapping without changing the draft itself.
    let previousWidth = input.clientWidth;
    const observer = new ResizeObserver(() => {
      if (input.clientWidth === previousWidth) return;
      previousWidth = input.clientWidth;
      resizeDraft();
    });
    observer.observe(input);
    return () => observer.disconnect();
  }, [draft]);
  return (
    <div className="composer-area">
      <div className="composer">
        <Textarea
          id={inputId}
          ref={textarea}
          aria-label="消息草稿"
          aria-describedby={feedbackId}
          placeholder={inputPlaceholder ?? (hasConversation ? "向 shikigen 发送指令或提问…" : "描述你想完成的任务，开始新会话…")}
          rows={2}
          value={draft}
          disabled={isInputDisabled}
          onChange={(event) => onChange(event.target.value)}
          onCompositionStart={() => { composition.current.active = true; }}
          onCompositionEnd={event => { composition.current = {active:false, endedAt:event.timeStamp}; }}
          onKeyDown={event => composerEnter(event.nativeEvent, canSend && Boolean(draft.trim()), onSend,
            composition.current.active, composition.current.endedAt)}
        />
        <div className="composer-toolbar">
          <span className="composer-status">
            <span className="status-dot" />
            {backendReady ? "后端已就绪" : "后端未连接"}{!isInputDisabled&&' · 可编辑草稿'}
          </span>
          <div {...stylex.props(styles.composerActions)}>
            {onCompact && hasConversation && (
              <Button type="button" variant="outline" size="sm" disabled={!canSend || isInputDisabled} onClick={onCompact}>
                压缩上下文
              </Button>
            )}
            {runStatus === 'interrupted' ? <Button type="button" size="sm" className="primary-button" disabled={isInputDisabled||writePending} onClick={onApproval}>处理审批</Button>
              : runStatus === 'running' ? <Button type="button" size="sm" className="primary-button" disabled={!canCancel} onClick={onCancel}>{writePending ? '确认取消中…' : '取消运行'}</Button>
              : <Button
                type="button"
                size="sm"
                className="primary-button"
                disabled={!canSend || !draft.trim()}
                aria-busy={sending}
                onClick={onSend}
              >
                {sending ? "确认发送中…" : "发送"}
                <ArrowUp size={16} />
              </Button>}
          </div>
        </div>
      </div>
      <div className="composer-footer">
        <span id={feedbackId} role="status" aria-live="polite" aria-atomic="true">{sending ? '确认发送中，可继续编辑草稿'
          : sendUnknown ? '发送结果待确认，请核对已提交消息；可编辑草稿'
          : storageIssue ? '草稿仅在本次应用中保留' : runStatus === 'running' || runStatus === 'interrupted'
          ? '可编辑草稿，运行结束后手动发送' : retentionHint ?? '草稿在本地保存，重启后保留'}</span>
        {onCommands && <button className="text-button" onClick={onCommands}>
          <kbd>{shortcut} K</kbd>命令面板
        </button>}
      </div>
    </div>
  );
}
