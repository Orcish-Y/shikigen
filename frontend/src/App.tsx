import { useBackendState } from "./useBackendState";
import { TrayNotice } from "./TrayNotice";
import { BackendLogs } from "./BackendLogs";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";
import {
  IconContext,
  SidebarSimple,
  ClockCounterClockwise,
  DownloadSimple,
  SlidersHorizontal,
} from "@phosphor-icons/react";
import { Navigation, History, type WorkspacePage } from "./components/Sidebar";
import type { ToolsWorkspaceHandle } from './components/tools/ToolsWorkspace';
import { ExtensionsWorkspace } from './components/tools/ExtensionsWorkspace';
import { Conversation, Composer, type ConversationActions } from "./components/Conversation";
import { Overlay } from "./components/Overlay";
import { ContentViewer } from './components/ContentViewer';
import type { ContentView } from './components/MessageBody';
import { SendRecovery, DraftCopy } from './components/SendRecovery';
import { ObservationStatus } from './components/ObservationStatus';
import { RunFailure } from './components/RunFailure';
import type { BackendSession } from "./backend-client";
import type { CancelTarget } from './conversation-state';
import { useConversations } from "./useConversations";
import { ApprovalRecovery } from './components/ApprovalRecovery';
import { useWorkspaceVisibility } from './useWorkspaceVisibility';
import { useWorkspaceExit, type WorkspaceExitGuard } from './useWorkspaceExit';
import { WorkspaceImageProvider } from './components/WorkspaceImage';
import { FileOpenConfirmation, WorkspaceFileOpenProvider, useWorkspaceFileOpening } from './components/WorkspaceFileOpen';
import { downloadConversationExport } from './conversation-export';
import { RunDetails, RunUsage } from './components/RunDetails';
import { ConversationIdentity } from './components/ConversationIdentity';
import { useNavigationLayout } from './useNavigationLayout';
import type { SidebarView } from './navigation-layout';
import { SidebarPanel } from './components/SidebarPanel';
import { CommandPanel } from './components/CommandPanel';
import type { CommandAction } from './command-panel';
import { useWorkspaceShortcuts } from './useWorkspaceShortcuts';
import { detectShortcutPlatform } from './workspace-shortcuts';
import { TitleBar } from './components/TitleBar';
import {AgentsWorkspace} from './components/agents/AgentsWorkspace';
import type {AgentEditorHandle} from './components/agents/AgentEditor';
import {ConversationAgentBadge} from './components/agents/ConversationAgentBadge';
import {NewConversationButton} from './components/agents/NewConversationButton';
import type {AgentPreview} from './agent-management';

export default function App() {
  const backend = useBackendState();
  const visible = useWorkspaceVisibility();
  const conversations = useConversations(backend.session, !backend.desktop, visible);
  const agentsWorkspace = useRef<AgentEditorHandle>(null);
  const exitGuard = useWorkspaceExit(agentsWorkspace);
  if (backend.desktop && (backend.error || backend.snapshot?.state !== "ready" || !backend.session)) {
    const state = backend.snapshot;
    const labels = {
      starting: "正在启动后端",
      ready: "后端已就绪",
      stopping: "正在关闭后端",
      reclaiming: "正在回收后端进程",
      failed: "后端启动或运行失败",
      stopped: "后端已停止",
    };
    return (
      <div className="app">
      <TitleBar connectionLabel={backend.error ? "无法读取后端状态" : labels[state?.state ?? "starting"]} />
      <main className="backend-screen" tabIndex={-1} aria-live="polite">
        <TrayNotice />
        <img src="/logo.svg" alt="" width="40" height="40" />
        <h1>{backend.error ? "无法读取后端状态" : labels[state?.state ?? "starting"]}</h1>
        <p>{backend.error ?? state?.error?.message ?? "正在准备运行环境，请稍候。"}</p>
        {state?.state === "failed" && (
          <p>
            {state.error?.code === "reclamation_unconfirmed"
              ? "正在继续确认退出状态，请保持此窗口打开。"
              : state.can_retry
                ? "修正问题后，可以手动重试启动后端。"
                : "正在处理退出，请稍候。"}
          </p>
        )}
        {state?.state === "failed" && (
          <button className="secondary-button" disabled={!state.can_retry || backend.retrying} onClick={() => void backend.retry()}>
            {backend.retrying ? "正在请求重试…" : "重试启动后端"}
          </button>
        )}
        {backend.retryError && <p role="alert">{backend.retryError}</p>}
        {state?.startup_id && state.error && <BackendLogs key={state.startup_id} startupId={state.startup_id} />}
      </main>
      </div>
    );
  }

  return <Workspace session={backend.session} conversations={conversations} agentsWorkspace={agentsWorkspace} exitGuard={exitGuard} />;
}

function isFileSourcePresent(reference:string, messageIdentity:string) {
  return [...document.querySelectorAll<HTMLElement>('.timeline [data-file-reference]')]
    .some(element => element.dataset.fileReference === reference
      && element.dataset.fileMessageIdentity === messageIdentity);
}

function Workspace({ session, conversations, agentsWorkspace, exitGuard }: {
  session: BackendSession | null;
  conversations: ReturnType<typeof useConversations>;
  agentsWorkspace: RefObject<AgentEditorHandle | null>;
  exitGuard: WorkspaceExitGuard;
}) {
  const backendReady = Boolean(session);
  const { sessions, active, activeId } = conversations;
  const [query, setQuery] = useState("");
  const [page, setPage] = useState<WorkspacePage>('chat');
  const pendingAgentDeletions = useMemo(() => new Set<string>(), [session]);
  const extensionsWorkspace = useRef<ToolsWorkspaceHandle>(null);
  const [mobilePanel, setMobilePanel] = useState<SidebarView | null>(null);
  const layout = useNavigationLayout(() => setMobilePanel(null));
  const historyReadingPosition = useRef(0);
  const workspace = useRef<HTMLDivElement>(null);
  const [overlay, setOverlay] = useState<"commands" | "details" | {conversationId:string} | ContentView | null>(null);
  const [cancelTarget, setCancelTarget] = useState<CancelTarget | null>(null);
  const [exportNotice, setExportNotice] = useState<{message:string; failed:boolean} | null>(null);
  const fileOpening = useWorkspaceFileOpening(session, activeId, conversations.visible);
  useLayoutEffect(() => {
    const workspaceElement = workspace.current;
    if (!workspaceElement) return;
    const measureWorkspace = () => workspaceElement.parentElement?.style.setProperty('--workspace-top', `${workspaceElement.getBoundingClientRect().top}px`);
    measureWorkspace();
    const observer = new ResizeObserver(measureWorkspace);
    observer.observe(workspaceElement);
    return () => observer.disconnect();
  }, []);
  function closeFileOpen() {fileOpening.controller?.closeFileOpen();}
  function requestFileOpen(reference:string, messageIdentity:string) {
    if (!session || session.signal.aborted || !conversations.visible || !fileOpening.controller) return;
    if (fileOpening.view.phase === 'preparing' || fileOpening.view.phase === 'opening') return;
    if (!isFileSourcePresent(reference, messageIdentity)) return;
    setOverlay(null); setCancelTarget(null); setMobilePanel(null);
    void fileOpening.controller.prepareFileOpen(reference, messageIdentity);
  }
  useEffect(() => {
    if (fileOpening.view.phase === 'idle') return;
    const checkReference = () => {
      if (!isFileSourcePresent(fileOpening.view.reference, fileOpening.view.messageIdentity))
        fileOpening.controller?.closeFileOpen();
    };
    checkReference();
    const observer = new MutationObserver(checkReference);
    const timeline = document.querySelector('.timeline');
    if (timeline) observer.observe(timeline, {childList:true, subtree:true, attributes:true, attributeFilter:['data-file-reference','data-file-message-identity']});
    return () => observer.disconnect();
  }, [fileOpening.controller, fileOpening.view.reference, fileOpening.view.messageIdentity, fileOpening.view.phase]);
  useEffect(() => {
    setOverlay(currentOverlay => currentOverlay && typeof currentOverlay === 'object' && 'image' in currentOverlay && currentOverlay.image ? null : currentOverlay);
  }, [session, conversations.visible]);
  useEffect(() => {
    if (cancelTarget && (!conversations.visible || !conversations.validCancelTarget(cancelTarget))) setCancelTarget(null);
  }, [cancelTarget, conversations]);
  function requestCancel() {
    const target = conversations.cancelTarget();
    if (!target) return;
    closeFileOpen(); setOverlay(null); setMobilePanel(null); setCancelTarget(target);
  }
  const previousConversation = useRef(activeId);
  const previousRun = useRef(conversations.run?.run_id);
  const timeline = useRef<ConversationActions>(null);
  useEffect(() => {
    setExportNotice(null);
  }, [activeId]);
  useEffect(() => {
    if (previousConversation.current !== activeId) {
      setOverlay(null);
    } else if (previousRun.current !== conversations.run?.run_id) {
      setOverlay(current => current === 'details' ? current : null);
    }
    previousConversation.current = activeId;
    previousRun.current = conversations.run?.run_id;
  }, [activeId, conversations.run?.run_id]);
  function openRunDetails() {
    if (!conversations.detailsAvailable) return;
    closeFileOpen(); setCancelTarget(null); setMobilePanel(null); setOverlay('details');
    void conversations.refreshRunDetails();
  }
  function inspectConversation(id:string) {
    setCancelTarget(null); setMobilePanel(null); closeFileOpen(); setOverlay({conversationId:id});
  }
  useEffect(()=>{
    conversations.setDetailsOpen(overlay==='details' && fileOpening.view.phase==='idle');
    return ()=>conversations.setDetailsOpen(false);
  },[overlay,fileOpening.view.phase,conversations.setDetailsOpen]);
  const shortcut = detectShortcutPlatform(navigator.platform) === 'mac' ? "⌘" : "Ctrl";

  function navigate(destination: WorkspacePage) {
    if (destination === page) return;
    leaveTools(() => {setPage(destination); setMobilePanel(null); setOverlay(null); setCancelTarget(null); closeFileOpen();});
  }
  function leaveTools(action:() => void) {
    if (page === 'extensions' && extensionsWorkspace.current) {
      setMobilePanel(null);setOverlay(null);extensionsWorkspace.current.requestLeave(action);
    } else if(page==='agents'&&agentsWorkspace.current){agentsWorkspace.current.requestLeave(action);}else action();
  }

  function toggleNavigation() {
    setOverlay(null); setCancelTarget(null); closeFileOpen();
    if (layout.isDesktop) layout.toggleDesktopNavigation();
    else setMobilePanel('navigation');
  }
  function openSidebar(view: SidebarView) {
    setOverlay(null); setCancelTarget(null); closeFileOpen();
    if (!layout.isDesktop) setMobilePanel(page === 'chat' && layout.breakpoint === 'phone' ? 'history' : view);
  }
  function openCommands() {
    setMobilePanel(null); setCancelTarget(null); closeFileOpen(); setOverlay('commands');
  }
  function openContent(view: ContentView) {
    setMobilePanel(null); setCancelTarget(null); closeFileOpen(); setOverlay(view);
  }
  function findConversation() {
    leaveTools(() => {
      setPage('chat');setOverlay(null); setCancelTarget(null); closeFileOpen();
      if (layout.isDesktop) requestAnimationFrame(() => document.querySelector<HTMLInputElement>('.search input')?.focus());
      else openSidebar('history');
    });
  }
  function createSession(agent?:AgentPreview) {
    if (!conversations.canCreate) return;
    leaveTools(() => {
      setPage('chat');timeline.current?.rememberReadingPosition();
      if(agent)void conversations.createWithAgent(agent);else void conversations.create();closeFileOpen(); setCancelTarget(null);
      setMobilePanel(null);setOverlay(null);
    });
  }
  function selectConversation(conversationId: string) {
    if (!sessions.some(conversation => conversation.id === conversationId)) return;
    leaveTools(() => {
      setPage('chat');timeline.current?.rememberReadingPosition();
      if (conversationId !== activeId) conversations.select(conversationId);
      closeFileOpen(); setCancelTarget(null); setMobilePanel(null); setOverlay(null);
    });
  }
  function executeCommand(action: CommandAction) {
    switch (action.kind) {
      case 'create-conversation': createSession(); break;
      case 'toggle-navigation': toggleNavigation(); break;
      case 'find-conversation': findConversation(); break;
      case 'run-details': openRunDetails(); break;
      case 'select-conversation': selectConversation(action.conversationId); break;
    }
  }
  function updateDraft(value: string) {
    conversations.updateDraft(value);
  }
  function exportConversation() {
    try {
      const filename = downloadConversationExport(conversations.captureExport());
      setExportNotice({message:`已发起导出：${filename}。保存结果以系统下载为准。`,failed:false});
    } catch (failure) {
      setExportNotice({message:`导出失败：${failure instanceof Error ? failure.message : String(failure)}`,failed:true});
    }
  }
  useWorkspaceShortcuts(fileOpening.view.phase !== 'idle' || cancelTarget ? 'other'
    : overlay === 'commands' ? 'commands' : overlay ? 'other'
    : !layout.isDesktop && mobilePanel ? mobilePanel === 'navigation' ? 'navigation' : 'other' : 'none', action => {
    switch (action) {
      case 'open-commands': openCommands(); break;
      case 'create-conversation': createSession(); break;
      case 'toggle-navigation': toggleNavigation(); break;
      case 'close-commands': setOverlay(null); break;
      case 'close-navigation': setMobilePanel(null); break;
    }
  });

  const navigation = <Navigation backendReady={backendReady}
    page={page} onNavigate={navigate}
    observationLabel={conversations.observationLabel}
    isCollapsed={layout.isCollapsed && mobilePanel !== 'navigation'}
    onToggle={mobilePanel ? () => setMobilePanel(null) : toggleNavigation} onCommands={openCommands}/>;
  const history = <History sessions={sessions} activeId={activeId} query={query} onQuery={setQuery}
    readingPosition={historyReadingPosition} isVisible={layout.isDesktop || mobilePanel === 'history'}
    onSelect={selectConversation} onCreate={createSession} creating={!conversations.canCreate}
    newConversationAction={<NewConversationButton session={session} disabled={!conversations.canCreate} onCreate={createSession} onManage={()=>navigate('agents')}/>}
    pagination={conversations.pagination} onInspect={inspectConversation}
    usageSummary={<RunUsage isCompact run={conversations.run} snapshotRead={conversations.observationView.snapshotRead}
      verification={conversations.observationView.usageVerification} onContinue={conversations.continueUsageVerification} onReload={conversations.reload}
      availability={conversations.detailsAvailability} onDetails={openRunDetails} disabled={!conversations.detailsAvailable}/>}/>;

  return (
    <WorkspaceFileOpenProvider onRequest={requestFileOpen}>
    <WorkspaceImageProvider session={session} threadId={activeId} isVisible={conversations.visible}>
    <IconContext.Provider value={{ weight: "regular", size: 18 }}>
      <div
        className={`app ${layout.isCollapsed ? "is-collapsed" : ""}`}
        data-navigation-breakpoint={layout.breakpoint}
      >
        <TitleBar isPreview={!session}
          connectionLabel={`${backendReady ? "后端已就绪" : "后端未连接"} · ${conversations.observationLabel}`} />
        <TrayNotice />
        <div className={`workspace ${page !== 'chat' ? 'extension-workspace' : ''}`} ref={workspace}>
          {layout.isDesktop && navigation}
          {layout.breakpoint === 'tablet' && <Navigation backendReady={backendReady}
            page={page} onNavigate={navigate}
            observationLabel={conversations.observationLabel} isCollapsed
            onToggle={() => openSidebar('navigation')} onCommands={openCommands}/>}
          {page === 'chat' && layout.isDesktop && history}
          {page === 'extensions' && <main className="tools-workspace" tabIndex={-1}>
            <ExtensionsWorkspace ref={extensionsWorkspace} session={session} onView={openContent}/>
          </main>}
          {page === 'agents' && <main className="tools-workspace" tabIndex={-1}>
            <AgentsWorkspace ref={agentsWorkspace} session={session} exitGuard={exitGuard} onNavigation={()=>openSidebar('navigation')} onOpenToolLibrary={()=>navigate('extensions')} onAgentDeletionObserved={conversations.observeAgentDeletion} pendingAgentDeletions={pendingAgentDeletions}/>
          </main>}
          <main className="chat-workspace" tabIndex={-1} hidden={page !== 'chat'}>
            <div className="chat-toolbar">
              <button
                className="icon-button mobile-navigation"
                aria-label="打开菜单"
                onClick={() => openSidebar("history")}
              >
                <SidebarSimple />
              </button>
              <button
                className="icon-button history-toggle"
                aria-label="打开会话列表"
                onClick={() => openSidebar("history")}
              >
                <ClockCounterClockwise />
              </button>
              <h1 title={activeId ? `${active.title}\n会话 ID：${activeId}` : undefined}>{active.title}</h1>
              {active.agent && <ConversationAgentBadge agent={active.agent}/>}
              {activeId && <button className="icon-button" aria-label="查看当前会话标题与时间" title="查看完整标题与时间"
                onClick={()=>inspectConversation(activeId)}><SlidersHorizontal size={15}/></button>}
              <span className="badge toolbar-badge">
                {conversations.statusLabel}
              </span>
              <div className="toolbar-actions">
                {conversations.run?.status === 'interrupted' && <button className="text-button"
                  onClick={()=>timeline.current?.locateApproval()}>处理审批</button>}
                <button
                  className="text-button"
                  onClick={exportConversation}
                  aria-label="导出当前会话"
                >
                  <DownloadSimple />
                  <span>导出</span>
                </button>
                <button
                  className="secondary-button"
                  onClick={openRunDetails}
                  aria-label="运行详情"
                  disabled={!conversations.detailsAvailable}
                  title={conversations.detailsAvailability}
                >
                  <SlidersHorizontal />
                  <span>运行详情</span>
                </button>
              </div>
            </div>
            <div className="workspace-notices" aria-label="会话提示">
            {conversations.error && <p className="business-notice" role="alert">{conversations.error}</p>}
            {exportNotice && <p className="business-notice" aria-label="会话导出" role={exportNotice.failed ? 'alert' : 'status'}>{exportNotice.message}</p>}
            <RunFailure run={conversations.run} onView={openContent} />
            {session && <ObservationStatus view={conversations.observationView} onReconnect={conversations.reconnect} onQuery={conversations.queryStatus} />}
            {conversations.notice && <p className="business-notice" role="status">{conversations.notice}</p>}
            {conversations.write && <section className="business-notice" aria-label={conversations.write.kind === 'approval' ? '审批结果核实' : '取消结果核实'}>
              <p role="status">{conversations.write.kind === 'approval'
                ? conversations.write.phase === 'pending' ? '正在确认审批提交…'
                  : conversations.write.verifying ? '正在核实审批请求及提交结果…'
                  : conversations.write.verified ? '已核实当前请求。可核对后手动重新提交；先前请求仍可能迟到生效。'
                  : conversations.write.failure?.status === 409 ? '审批已变化，请核实同一运行；以当前请求和实际处理记录为准。'
                  : conversations.write.failure?.status === 422 ? '审批校验未通过，选择和服务端校验详情已保留；核实后可修改并手动提交。'
                  : conversations.write.failure?.status === 503 ? '审批暂不可提交，已保留输入；核实与重新提交需等待服务端指定时间。'
                  : '审批提交结果待确认，请核实当前请求；不会自动再次提交。'
                : conversations.write.phase === 'pending' ? '正在确认取消结果…'
                  : conversations.write.verifying ? '取消结果待确认，正在查询真实状态…'
                  : conversations.write.verified ? '已核实运行仍未结束。可以再次手动确认取消；先前请求仍可能迟到生效。'
                  : '取消结果待确认，请查询真实状态；不会自动再次取消。'}</p>
              {conversations.write.phase === 'unknown' && <button className="secondary-button"
                disabled={conversations.write.verifying} onClick={() => void conversations.queryStatus()}>{conversations.write.kind === 'approval' ? '核实审批结果' : '核实取消结果'}</button>}
              {conversations.write.failure && <details><summary>请求／核实错误详情</summary>
                <pre className="request-error">{JSON.stringify(conversations.write.failure, null, 2)}</pre></details>}
            </section>}
            {conversations.savedContent === 'reading' && <p className="business-notice" role="status">正在读取已保存内容</p>}
            {conversations.savedContent === 'error' && <section className="business-notice" aria-label="保存内容读取">
              <p role="alert">已保存内容读取失败，已有记录和预览已保留，运行结果不变。</p>
              <button className="secondary-button" onClick={() => void conversations.retrySavedContent()}>读取已保存内容</button>
              <details><summary>读取错误详情</summary><pre className="request-error">{JSON.stringify(conversations.savedContentFailure, null, 2)}</pre></details>
            </section>}
            {conversations.sendFailure && conversations.submission?.status !== 'unknown' && <details className="business-notice">
              <summary>发送请求错误详情</summary>
              <pre style={{maxHeight:240, overflow:'auto', whiteSpace:'pre-wrap'}}>{JSON.stringify(conversations.sendFailure, null, 2)}</pre>
            </details>}
            {conversations.verifying && <p className="business-notice" role="status">正在核实当前运行状态…</p>}
            {conversations.storageIssue && <p className="business-notice" role="alert">{conversations.storageIssue}</p>}
            {conversations.titleStorageIssue && <p className="business-notice" role="alert">{conversations.titleStorageIssue}</p>}
            <ApprovalRecovery records={conversations.approvalRecoveryRecords} onView={openContent}/>
            {conversations.missing && <section className="business-notice" aria-label="会话文字保留">
              <p>会话不存在；草稿和提交原文仍保留，可以复制到新会话后手动发送。</p>
              <DraftCopy text={conversations.draft || conversations.submission?.text || ''}
                onTransfer={() => void conversations.copyDraftToNewConversation()} />
            </section>}
            {conversations.submission?.status === 'unknown' && <SendRecovery key={`${activeId}:${conversations.submission.id}`}
              record={conversations.submission} messages={conversations.submittedUserMessages}
              ready={conversations.canConfirmSend} canStart={conversations.canSendAsNewTask}
              loading={conversations.loading} status={conversations.statusLabel} onQuery={conversations.reload}
              onConfirm={conversations.confirmSend} onNewTask={conversations.sendAsNewTask} />}
            {conversations.protocolIssue && <details className="business-notice">
              <summary>最近协议问题（只读原文）</summary>
              <p>{conversations.protocolIssue.message}</p>
              <pre style={{maxHeight:320, overflow:'auto', whiteSpace:'pre-wrap'}}>{typeof conversations.protocolIssue.raw === 'string'
                ? conversations.protocolIssue.raw : JSON.stringify(conversations.protocolIssue.raw, null, 2)}</pre>
            </details>}
            {session && activeId && <button className="text-button" onClick={conversations.reload} disabled={conversations.sending || conversations.loading}>刷新数据</button>}
            </div>
            <Conversation
              ref={timeline}
              compactionView={conversations.compactionView}
              readingPositions={conversations.readingPositions}
              factsReady={conversations.readingFactsReady}
              visible={conversations.visible}
              acceptedSendId={conversations.acceptedSendId}
              approvalStatus={conversations.approvalStatus}
              approvalIdentity={conversations.run?.run_id}
              approvals={{records:conversations.approvalCards, draft:conversations.approvalDraft,
                activeRunId:conversations.run?.run_id ?? null, canVerify:conversations.canReconnect,
                currentIdentity:conversations.approvalDraft?.identity ?? null, acceptedIdentity:conversations.acceptedApproval,
                isPending:conversations.write?.phase === 'pending' || Boolean(conversations.write?.verifying),
                canEdit:conversations.canEditApproval, canSubmit:conversations.canSubmitApproval,
                onChoose:conversations.chooseApproval, onSubmit:conversations.submitApproval, onVerify:conversations.reconnect}}
              canCancel={conversations.canCancel}
              onCancel={requestCancel}
              toolPreferences={conversations.toolPreferences}
              preview={!session}
              session={active}
              readState={conversations.historyState}
              onView={openContent}
              onSuggestion={(text) => {
                if (document.querySelector('dialog[open]') || !conversations.appendExample(activeId, text)) return;
                // Focus only as part of this click; delayed reads never schedule focus.
                document.getElementById("message-draft")?.focus();
              }}
            />
            <Composer
              onCompact={conversations.compactContext}
              backendReady={backendReady}
              canSend={conversations.canSend}
              sending={conversations.sending}
              onSend={() => {
                conversations.send(conversations.draft);
              }}
              draft={conversations.draft}
              hasConversation={Boolean(activeId)}
              onChange={updateDraft}
              onCommands={openCommands}
              shortcut={shortcut}
              runStatus={conversations.run?.status}
              storageIssue={conversations.storageIssue}
              sendUnknown={conversations.submission?.status === 'unknown'}
              onApproval={() => {
                timeline.current?.locateApproval();
              }}
              onCancel={requestCancel}
              canCancel={conversations.canCancel}
              writePending={conversations.write?.phase === 'pending' || conversations.write?.verifying}
            />
          </main>
        </div>
        {fileOpening.view.phase === 'idle' && !cancelTarget && !overlay && !layout.isDesktop && mobilePanel &&
          <SidebarPanel view={mobilePanel} onSwitch={setMobilePanel} onClose={() => setMobilePanel(null)}
            navigation={navigation} history={page === 'chat' ? history : null} chatHistory={page === 'chat'}/>}
        {fileOpening.view.phase !== 'idle' && <Overlay title="打开本地文件？" initialFocus="#cancel-file-open" onClose={closeFileOpen}>
          <FileOpenConfirmation view={fileOpening.view} onClose={closeFileOpen}
            onConfirm={() => {
              if (!isFileSourcePresent(fileOpening.view.reference, fileOpening.view.messageIdentity)) {closeFileOpen(); return;}
              void fileOpening.controller?.confirmFileOpen();
            }}
            onPrepare={() => void fileOpening.controller?.prepareFileOpen(fileOpening.view.reference, fileOpening.view.messageIdentity)}/>
        </Overlay>}
        {fileOpening.view.phase === 'idle' && cancelTarget && <Overlay title="取消本次运行？" initialFocus="#continue-running" onClose={() => setCancelTarget(null)}>
          <div className="cancel-confirmation">
            <p className="cancel-conversation">所属会话：{sessions.find(conversation => conversation.id === cancelTarget.threadId)?.title ?? '新会话'}</p>
            <p>取消不会撤销已经发生的工具操作，已开始的操作也不保证立即停止。</p>
            <div className="confirmation-actions">
              <button id="continue-running" className="secondary-button" onClick={() => setCancelTarget(null)}>继续运行</button>
              <button className="primary-button danger-button" onClick={() => {
                const target = cancelTarget; setCancelTarget(null); void conversations.cancel(target);
              }}>确认取消</button>
            </div>
          </div>
        </Overlay>}
        {fileOpening.view.phase === 'idle' && overlay === "commands" && (
          <CommandPanel shortcut={shortcut} onExecute={executeCommand} onClose={() => setOverlay(null)}
            context={{conversations:sessions, isDesktop:layout.isDesktop, isNavigationCollapsed:layout.isCollapsed,
              createUnavailableReason:conversations.canCreate ? null : conversations.createAvailability,
              detailsUnavailableReason:conversations.detailsAvailable ? null : conversations.detailsAvailability}}/>
        )}
        {fileOpening.view.phase === 'idle' && overlay === "details" && (
          <Overlay title="运行详情" variant="drawer" onClose={() => setOverlay(null)}>
            <RunDetails key={`${activeId}:${conversations.run?.run_id}`} threadId={activeId} title={active.title}
              onContinueUsage={conversations.continueUsageVerification}
              view={conversations.observationView} availability={conversations.detailsAvailability}
              onRefresh={conversations.refreshDetails} onRefreshEvents={conversations.refreshRunEvents} onReload={conversations.reload}
              onReconnect={conversations.reconnect} onQuery={conversations.queryStatus}
              onApproval={()=>{setOverlay(null);queueMicrotask(()=>timeline.current?.locateApproval());}}
              onClose={()=>setOverlay(null)}/>
          </Overlay>
        )}
        {fileOpening.view.phase === 'idle' && overlay && typeof overlay === 'object' && 'conversationId' in overlay && <Overlay
          title="会话标题与时间" variant="drawer" onClose={()=>setOverlay(null)}>
          <ConversationIdentity session={sessions.find(conversation=>conversation.id===overlay.conversationId) ?? active}/>
        </Overlay>}
        {fileOpening.view.phase === 'idle' && overlay && typeof overlay === 'object' && 'title' in overlay && <Overlay title={overlay.title} variant="drawer" onClose={() => setOverlay(null)}>
          {overlay.approval && <p className="business-notice">只读参数 · {conversations.approvalCards.some(record=>
            record.identity === overlay.approval!.identity && record.resolution) || ['completed','cancelled','error'].includes(
              conversations.observationView.runStatuses[overlay.approval.runId] ?? '')
            ? '审批已处理或运行已结束，以下为历史内容' : '仅供核对，不在此处审批'}</p>}
          <ContentViewer view={overlay.preview && conversations.run && ['completed','cancelled','error'].includes(conversations.run.status)
            ? {...overlay, generating:false} : overlay} />
        </Overlay>}
      </div>
    </IconContext.Provider>
    </WorkspaceImageProvider>
    </WorkspaceFileOpenProvider>
  );
}
