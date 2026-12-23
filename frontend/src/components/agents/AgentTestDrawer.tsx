import {useEffect,useId,useLayoutEffect,useRef,useState,useSyncExternalStore,type RefObject} from 'react';
import * as stylex from '@stylexjs/stylex';
import {AgentTestController,type AgentTestClient} from '../../agent-test-state';
import type {AgentConfigurationDraft} from '../../agent-management';
import {ChatReadingPositions} from '../../chat-reading-position';
import {ToolCardPreferences} from '../../tool-card-preferences';
import {collectApprovalRecords} from '../../approval-decisions';
import {presentMessage} from '../../message-presentation';
import {Conversation,Composer,type ConversationActions} from '../Conversation';
import {ContentViewer} from '../ContentViewer';
import type {ContentView} from '../MessageBody';
import {RunFailure} from '../RunFailure';
import {RunUsage} from '../RunDetails';
import {emptyConversation} from '../../conversation-state';
import {Button} from '../ui/button';
import {theme} from '../../theme.stylex';

const styles=stylex.create({
  entry:{position:'absolute',right:0,top:'50%',zIndex:2},
  drawer:{position:'absolute',insetBlock:0,right:0,width:{default:560,'@media (max-width: 767px)':'100%'},maxWidth:'100%',display:'flex',flexDirection:'column',minHeight:0,backgroundColor:theme['--canvas'],borderLeft:`1px solid ${theme['--border']}`,boxShadow:theme['--panel-shadow'],zIndex:3},
  expanded:{left:0,width:'100%'},
  header:{display:'flex',alignItems:'center',flexWrap:'wrap',gap:8,padding:12,borderBottom:`1px solid ${theme['--border']}`,flexShrink:0},
  title:{flexGrow:1,minWidth:0,fontSize:14,margin:0,overflowWrap:'anywhere'},
  expandButton:{display:{default:'inline-flex','@media (max-width: 767px)':'none'}},
  note:{fontSize:12,color:theme['--muted'],margin:0,paddingBlock:6,paddingInline:12,flexShrink:0},
  body:{display:'flex',flexDirection:'column',flexGrow:1,minHeight:0,overflow:'hidden'},
  readingControls:{position:'static',flexShrink:0,paddingBlock:4,paddingInline:12},
  details:{overflowY:'auto',minHeight:0,flexGrow:1,padding:16},
  feedback:{padding:12,margin:0,fontSize:13},
});

export function AgentTestDrawer({session,draft,onBindClose,drawerRegionRef,shouldCollapse=false}:{session:Partial<AgentTestClient>;draft:AgentConfigurationDraft;onBindClose:(closeFn:()=>Promise<void>)=>void;drawerRegionRef?:RefObject<HTMLElement|null>;shouldCollapse?:boolean}) {
  const composerId=useId();
  const [controller]=useState(()=>new AgentTestController(session));
  const state=useSyncExternalStore(controller.subscribe,controller.getSnapshot);
  const [readingPositions,setReadingPositions]=useState(()=>new ChatReadingPositions());
  const [toolPreferences,setToolPreferences]=useState(()=>new ToolCardPreferences());
  const [isOpen,setOpen]=useState(false),[isExpanded,setExpanded]=useState(false);
  const [contentView,setContentView]=useState<ContentView|null>(null);
  const entryRef=useRef<HTMLButtonElement>(null);
  const localDrawerRef=useRef<HTMLElement>(null);
  const drawerRef=drawerRegionRef??localDrawerRef;
  const returnToConversationRef=useRef<HTMLButtonElement>(null);
  const conversationRef=useRef<ConversationActions>(null);
  const shouldRestoreEntryFocus=useRef(false);
  function collapseDrawer() {
    conversationRef.current?.rememberReadingPosition();
    shouldRestoreEntryFocus.current=true;
    setOpen(false);
  }
  function showContent(view:ContentView) {
    conversationRef.current?.rememberReadingPosition();
    setContentView(view);
  }
  useLayoutEffect(()=>{
    if(isOpen)(contentView?returnToConversationRef.current:drawerRef.current)?.focus({preventScroll:true});
    else if(shouldRestoreEntryFocus.current){
      shouldRestoreEntryFocus.current=false;
      entryRef.current?.focus({preventScroll:true});
    }
  },[isOpen,contentView,drawerRef]);
  useEffect(()=>{
    if(!isOpen)return;
    function dismissOnEscape(event:KeyboardEvent) {
      if(event.key!=='Escape'||event.repeat||event.defaultPrevented||event.isComposing||event.keyCode===229)return;
      if(document.querySelector('dialog[open]'))return;
      event.preventDefault();
      if(contentView)setContentView(null);
      else collapseDrawer();
    }
    window.addEventListener('keydown',dismissOnEscape);
    return()=>window.removeEventListener('keydown',dismissOnEscape);
  },[isOpen,contentView]);
  useLayoutEffect(()=>{onBindClose(controller.close);},[controller,onBindClose]);
  useEffect(()=>()=>controller.dispose(),[controller]);
  useEffect(()=>{
    if(!shouldCollapse)return;
    conversationRef.current?.rememberReadingPosition();
    setOpen(false);
  },[shouldCollapse]);
  const hasDraftChanges=state.lastDraft!==null&&state.lastDraft!==JSON.stringify(draft);
  const run=state.run;
  const status=state.closing?'正在结束测试…':state.cancelling?'正在停止测试…':state.isResultUnknown?'结果未确认':run?.status==='interrupted'?'测试等待审批':run?.status==='running'?'测试运行中':run?.status==='cancelled'?'已取消':run?.status==='error'?'运行失败':run?.status==='completed'?'已完成':'开始草稿测试';
  const approvalRecords=collectApprovalRecords(state.events);
  return <>
    {!isOpen&&<Button ref={entryRef} xstyle={styles.entry} aria-label="打开智能体测试" disabled={shouldCollapse} onClick={()=>setOpen(true)}>测试{run?.status==='interrupted'?' · 待审批':run?.status==='running'?' · 运行中':''}</Button>}
    {isOpen&&<aside ref={drawerRef} tabIndex={-1} {...stylex.props(styles.drawer,isExpanded&&styles.expanded)} aria-label="智能体草稿测试">
      <header {...stylex.props(styles.header)}><h2 {...stylex.props(styles.title)}>{draft.icon??'🤖'} {draft.name||'未命名智能体'}</h2>
        <Button variant="ghost" xstyle={styles.expandButton} onClick={()=>setExpanded(value=>!value)}>{isExpanded?'恢复抽屉':'扩展测试'}</Button>
        <Button variant="ghost" onClick={collapseDrawer}>收起测试</Button>
        <Button variant="outline" disabled={state.closing} onClick={()=>void controller.close().then(()=>{
          setReadingPositions(new ChatReadingPositions());
          setToolPreferences(new ToolCardPreferences());
          setContentView(null);
        }).catch(()=>{})}>清空并重新测试</Button>
      </header>
      <p {...stylex.props(styles.note)}>使用当前草稿 · 仅在本次编辑期间保留</p>
      {hasDraftChanges&&<p {...stylex.props(styles.note)} role="status">草稿已修改，下一次发送使用新配置；当前上下文保留。</p>}
      <p {...stylex.props(styles.note)} role="status">{status}</p>
      {state.notice&&<p {...stylex.props(styles.note)} role="status">{state.notice}</p>}
      {state.error&&<div {...stylex.props(styles.feedback)} role="alert">{state.error}</div>}
      {contentView?<div {...stylex.props(styles.details)}><Button ref={returnToConversationRef} onClick={()=>setContentView(null)}>返回测试对话</Button><ContentViewer view={contentView}/></div>:<div {...stylex.props(styles.body)}>
        <RunFailure run={run} onView={showContent}/>
        <Conversation ref={conversationRef} readingPositions={readingPositions} readingControlsXstyle={styles.readingControls} session={{id:run?.thread_id??'empty-test',title:draft.name,group:'日期待确认',summary:'',messages:state.messages.map(presentMessage),runStatuses:state.runStatuses}}
          compactionView={controller.getCompactionView()}
          agentIdentity={{name:draft.name,icon:draft.icon??null}} onSuggestion={controller.updateInput} onView={showContent} visible={isOpen} acceptedSendId={state.acceptedSendId}
          toolPreferences={toolPreferences} canCancel={controller.canCancel()} onCancel={()=>void controller.cancel()}
          approvalStatus={run?.status==='interrupted'?'测试等待审批':null}
          approvals={{records:approvalRecords,draft:state.approvalDraft,currentIdentity:state.approvalDraft?.identity??null,
            acceptedIdentity:state.acceptedApprovalIdentity,isPending:state.isApproving,activeRunId:run?.run_id??null,canVerify:false,
            canEdit:controller.canEditApproval,canSubmit:controller.canSubmitApproval,onChoose:controller.chooseApproval,onSubmit:controller.submitApproval}}
          emptyState={<div {...stylex.props(styles.note)}>向 {draft.name||'当前智能体'} 发送消息，测试当前草稿。</div>}/>
        {run&&<RunUsage isCompact run={run} snapshotRead={emptyConversation.snapshotRead} availability="尚未开始测试" onView={showContent}/>}
        <Composer inputId={`test-${composerId}`} backendReady isInputDisabled={!controller.canEditInput()} canSend={controller.canSend()} sending={state.sending} draft={state.input} onChange={controller.updateInput} onSend={()=>void controller.send(draft)}
          onCompact={run?()=>void controller.send(draft,'/compact'):undefined}
          shortcut="Ctrl" runStatus={run?.status} canCancel={controller.canCancel()} onCancel={()=>void controller.cancel()} writePending={state.cancelling||state.isApproving}
          onApproval={()=>conversationRef.current?.locateApproval()}
          retentionHint="输入仅在本次编辑期间保留" inputPlaceholder={`向 ${draft.name||'当前智能体'} 发送测试消息…`}/>
      </div>}
    </aside>}
  </>;
}
