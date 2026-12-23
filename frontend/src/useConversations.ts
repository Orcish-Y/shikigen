import { useEffect, useState, useSyncExternalStore } from "react";
import { runStatusLabels, type BackendSession } from "./backend-client";
import { ConversationStore, emptyConversation } from "./conversation-state";
import { demoSessions, type Session } from "./data/demo";
import { presentMessage } from './message-presentation';
import { ToolCardPreferences } from './tool-card-preferences';
import { ChatReadingPositions, readingHistoryReady } from './chat-reading-position';
import { observationLabels } from './observation-recovery';
import { collectApprovalRecords, type ApprovalChoice } from './approval-decisions';
import { captureConversationExport, collectExportRunOutcomes } from './conversation-export';
import { appendTaskExample, displayConversationTitle } from './conversation-titles';
import { presentConversationTime } from './conversation-time';
import { useConversationTime } from './useConversationTime';
import type {ConversationAgent} from './agent-management';

/** 在 App 中挂载，工作台卸载或 BackendSession 换代不会重建会话所有者。 */
export function useConversations(session: BackendSession | null, previewMode = false, visible = true) {
  const [store] = useState(() => new ConversationStore());
  const [toolPreferences] = useState(() => new ToolCardPreferences());
  const [readingPositions] = useState(() => new ChatReadingPositions());
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const [preview, setPreview] = useState(demoSessions);
  const [previewId, setPreviewId] = useState(demoSessions[0].id);
  const [previewDrafts, setPreviewDrafts] = useState<Record<string, string>>({});
  const displayTime = useConversationTime(visible);
  useEffect(() => {store.setVisible(visible);}, [store, visible]);
  useEffect(() => {
    store.setSession(session);
    return () => store.setSession(null);
  }, [store, session]);

  const activeId = previewMode ? previewId : state.activeId;
  const view = state.views[activeId] ?? emptyConversation;
  const sessions: Session[] = previewMode ? preview : state.threads.map(thread => {
    const time = presentConversationTime(thread.updated_at, displayTime);
    return {
      id: thread.id, title: displayConversationTitle(thread.title, state.temporaryTitles[thread.id]), group: time.group, time,
      summary: time.relative,
      status: thread.run_status ? runStatusLabels[thread.run_status] : "未开始",
      messages: (state.views[thread.id]?.messages ?? []).map(presentMessage),
      runStatuses:state.views[thread.id]?.runStatuses,
      agent:thread.agent_id && thread.agent_name ? {id:thread.agent_id,name:thread.agent_name,icon:thread.agent_icon ?? null,is_deleted:thread.agent_is_deleted ?? false} : undefined,
    };
  });
  const active = sessions.find(conversation => conversation.id === activeId) ?? {
    id: activeId, title: activeId ? displayConversationTitle(null, state.temporaryTitles[activeId])
      : "新会话", group: "日期待确认" as const,
    summary: "", messages: [],
  };
  let statusLabel = "未开始";
  if (activeId) {
    if (view.run) statusLabel = runStatusLabels[view.run.status];
    else if (view.history === "ready" && view.verified) statusLabel = "未开始";
    else if (view.history === "error") statusLabel = "读取失败";
    else statusLabel = "读取中";
  }
  return {
    sessions, active, activeId, toolPreferences, readingPositions, visible,
    captureExport:() => {
      // 点击时向事实所有者读取，避免异步渲染落后于最新提交；不发起任何请求。
      const currentState = store.getSnapshot();
      const currentThreadId = previewMode ? previewId : currentState.activeId;
      const currentView = currentState.views[currentThreadId] ?? emptyConversation;
      return captureConversationExport({threadId:currentThreadId,
        title:displayConversationTitle(currentState.threads.find(thread=>thread.id===currentThreadId)?.title,
          currentState.temporaryTitles[currentThreadId]),
        messages:previewMode ? [] : currentView.messages,
        runOutcomes:collectExportRunOutcomes(currentView.runStatuses,currentView.events,currentView.run)});
    },
    readingFactsReady:previewMode || readingHistoryReady(view),
    acceptedSendId:view.acceptedSendId,
    select: (id: string) => previewMode ? setPreviewId(id) : store.select(id),
    canCreate:!previewMode && store.canCreate(),
    createAvailability:previewMode ? '界面预览未连接真实后端' : !session || session.signal.aborted ? '后端未连接'
      : !visible ? '工作台暂不可见' : state.creating ? '正在创建会话，请稍候'
      : state.listing ? '正在读取会话列表，请稍候' : '新建会话',
    create: async () => {
      if (!previewMode) return store.openNewConversation();
      const conversation: Session = { id: crypto.randomUUID(), title: "新会话", group: "今天", summary: "尚未开始对话", messages: [] };
      setPreview(conversations => [conversation, ...conversations]);
      setPreviewId(conversation.id);
    },
    createWithAgent:(agent:ConversationAgent)=>store.create(undefined,agent),
    observeAgentDeletion:(agentId:string,isDeleted:boolean)=>{if(session)store.observeAgentDeletion(session,agentId,isDeleted);},
    send: (message: string) => store.send(message),
    compactContext: previewMode ? undefined : store.compactContext,
    compactionView: previewMode ? undefined : view,
    submission: state.submissions[activeId],
    confirmSend: (seq:number, id:string) => store.confirmSend(seq, id),
    sendAsNewTask: (id:string) => store.sendAsNewTask(id),
    canSendAsNewTask: !previewMode && store.canSendAsNewTask(),
    submittedUserMessages: view.messages.filter(message => message.content.type === 'human' && !message.preview),
    canConfirmSend: view.verified && view.history === 'ready',
    missing: view.missing,
    copyDraftToNewConversation: store.copyDraftToNewConversation,
    storageIssue: state.storageIssue,
    titleStorageIssue:state.titleStorageIssue,
    draft: (previewMode ? previewDrafts[activeId] : activeId ? state.drafts[activeId] : state.newConversationDraft) ?? "",
    updateDraft: (value: string) => {
      if (previewMode) setPreviewDrafts(current => ({ ...current, [activeId]: value }));
      else store.updateDraft(value);
    },
    appendExample: (threadId: string, example: string) => {
      // A stale UI action never writes to a newly selected conversation.
      if (previewMode) {
        if (threadId !== previewId) return false;
        setPreviewDrafts(current => ({...current, [threadId]:appendTaskExample(current[threadId] ?? '', example)}));
      } else {
        const currentState = store.getSnapshot();
        if (currentState.activeId !== threadId || threadId && currentState.views[threadId]?.history !== 'ready') return false;
        store.updateDraft(appendTaskExample(threadId ? currentState.drafts[threadId] ?? '' : currentState.newConversationDraft, example));
      }
      return true;
    },
    run: view.run, statusLabel: previewMode ? "示例会话" : statusLabel,
    detailsAvailable:!previewMode && Boolean(view.run),
    detailsAvailability:previewMode ? '示例预览暂无真实运行' : view.run ? '查看当前运行'
      : view.history === 'ready' && view.verified ? '尚未开始运行'
      : view.history === 'error' ? '运行身份读取失败' : activeId ? '运行身份正在读取' : '请先选择会话',
    refreshRunDetails:store.refreshRunDetails,
    continueUsageVerification:store.continueUsageVerification,
    setDetailsOpen:store.setDetailsOpen,
    refreshDetails:store.refreshDetails,
    refreshRunEvents:store.refreshRunEvents,
    historyState: previewMode || !activeId ? "ready" as const : view.history,
    loading: state.listing || view.history === "loading",
    verifying: Boolean(view.run && !view.verified && !view.error),
    creating: state.creating, sending: view.sending || !activeId && state.creating,
    error: view.error,
    protocolIssue:view.protocolIssue,
    sendFailure:view.sendFailure,
    observationView:view,
    observationLabel:previewMode ? '示例观察' : observationLabels[view.observation],
    reconnect:store.reconnect,
    canReconnect:!previewMode && store.canReconnect(),
    queryStatus:store.queryStatus,
    canCancel:!previewMode && store.canCancel(),
    cancelTarget:() => store.cancelTarget(),
    cancel:(target:Parameters<ConversationStore['cancel']>[0]) => store.cancel(target),
    validCancelTarget:(target:Parameters<ConversationStore['canCancel']>[0]) => store.canCancel(target),
    write:view.write,
    approvalCards:previewMode ? [] : collectApprovalRecords(view.events),
    approvalRecoveryRecords:previewMode ? [] : state.approvalBackups.filter(record=>record.threadId===activeId
      &&(record.submission?.status==='unknown'||!collectApprovalRecords(view.events).some(approval=>approval.identity===record.draft.identity))),
    approvalDraft:view.approvalDraft,
    currentApproval:view.approval,
    acceptedApproval:view.acceptedApproval,
    canEditApproval:(identity:string) => !previewMode && store.canEditApproval(identity),
    canSubmitApproval:(identity:string) => !previewMode && store.canSubmitApproval(identity),
    chooseApproval:(identity:string, interruptId:string, index:number, choice:Partial<ApprovalChoice>) => store.chooseApproval(identity, interruptId, index, choice),
    submitApproval:(identity:string) => store.submitApproval(identity),
    savedContent:view.savedContent,
    savedContentFailure:view.savedContentFailure,
    retrySavedContent:store.retrySavedContent,
    approvalStatus: previewMode || view.run?.status !== 'interrupted' ? null
      : view.approval?.verified ? '审批请求已核实，等待处理。'
      : view.observation === 'connecting' || view.observation === 'open' ? '正在重建审批请求…'
      : '审批尚未恢复，请刷新数据重新核实。',
    pagination: previewMode ? undefined : {
      loaded: state.listLoaded, refreshing: state.listing, loadingMore: state.loadingMore,
      hasMore: state.nextCursor !== null, listError: state.listError, pageError: state.pageError,
      onMore: store.loadMore, onReload: store.reloadThreads,
    },
    notice: state.notice,
    canSend: !previewMode && store.canSend(),
    reload: store.reload,
  };
}
