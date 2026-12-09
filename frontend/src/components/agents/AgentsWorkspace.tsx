import {useEffect,useImperativeHandle,useMemo,useRef,useState,type Ref} from 'react';
import * as stylex from '@stylexjs/stylex';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {ArrowLeft, List, Robot} from '@phosphor-icons/react';
import type {BackendSession} from '../../backend-client';
import {hasSameToolIdentity,type ToolPreview} from '../../tool-catalog';
import type {AgentCatalog, AgentConfigurationRead, AgentPreview} from '../../agent-management';
import {theme} from '../../theme.stylex';
import {Button} from '../ui/button';
import {Input} from '../ui/input';
import {FilterSwitch} from '../ui/filter-switch';
import {CopyContent} from '../ContentViewer';
import {Overlay} from '../Overlay';
import {useAgentActions} from './useAgentActions';
import {AgentEditor,type AgentEditorHandle,type AgentEditorSession} from './AgentEditor';
import type {WorkspaceExitGuard} from '../../useWorkspaceExit';

const styles = stylex.create({
  workspace:{display:'grid',gridTemplateColumns:{default:'280px minmax(0, 1fr)','@media (max-width: 767px)':'minmax(0, 1fr)'},flexGrow:1,minHeight:0,minWidth:0,overflow:'hidden'},
  library:{display:'flex',flexDirection:'column',minHeight:0,minWidth:0,backgroundColor:theme['--sidebar'],borderRight:`1px solid ${theme['--border']}`},
  libraryHeader:{display:'flex',flexDirection:'column',gap:12,padding:16,borderBottom:`1px solid ${theme['--border']}`},
  heading:{display:'flex',alignItems:'center',gap:8,fontSize:16,fontWeight:600,margin:0},
  categories:{display:'flex'},
  category:{paddingBlock:3,paddingInline:6,borderRadius:4,fontSize:11,fontWeight:500,backgroundColor:theme['--border']},
  entries:{listStyleType:'none',padding:10,margin:0,overflowY:'auto',minHeight:0,flexGrow:1},
  entry:{display:'flex',width:'100%',flexDirection:'column',alignItems:'stretch',gap:8,height:'auto',whiteSpace:'normal',textAlign:'left',padding:12,marginBottom:8,borderColor:theme['--border'],backgroundColor:theme['--canvas']},
  selectedEntry:{borderColor:theme['--accent'],backgroundColor:theme['--accent-soft']},
  entryTitle:{display:'flex',alignItems:'center',gap:8,overflowWrap:'anywhere'},
  description:{margin:0,fontSize:12,color:theme['--muted'],overflowWrap:'anywhere',whiteSpace:'pre-wrap'},
  tags:{display:'flex',gap:6,flexWrap:'wrap',alignItems:'center'},
  tag:{border:`1px solid ${theme['--border']}`,borderRadius:4,paddingBlock:2,paddingInline:6,fontSize:11,color:theme['--secondary'],backgroundColor:theme['--sidebar']},
  defaultTag:{color:theme['--accent'],backgroundColor:theme['--accent-soft']},
  footer:{display:'flex',alignItems:'center',justifyContent:'space-between',gap:8,padding:12,borderTop:`1px solid ${theme['--border']}`,fontSize:12,color:theme['--muted']},
  preview:{minWidth:0,minHeight:0,overflowY:'auto',backgroundColor:theme['--sidebar'],containerType:'inline-size'},
  toolbar:{display:'flex',alignItems:'center',flexWrap:'wrap',gap:8,position:'sticky',top:0,zIndex:1,minHeight:48,paddingBlock:6,paddingInline:{default:24,'@media (max-width: 767px)':12},backgroundColor:theme['--canvas'],borderBottom:`1px solid ${theme['--border']}`},
  toolbarTitle:{flexGrow:1,minWidth:0,overflow:'hidden',textOverflow:'ellipsis',whiteSpace:'nowrap'},
  previewActions:{paddingInline:{default:24,'@media (max-width: 767px)':16},paddingTop:12},
  body:{maxWidth:1280,marginInline:'auto',padding:{default:24,'@media (max-width: 767px)':16}},
  summary:{display:'flex',gap:16,alignItems:'flex-start',padding:24,backgroundColor:theme['--canvas'],border:`1px solid ${theme['--border']}`,borderRadius:theme['--radius'],marginBottom:24},
  avatar:{display:'flex',alignItems:'center',justifyContent:'center',width:48,height:48,flexShrink:0,fontSize:28,backgroundColor:theme['--accent-soft'],borderRadius:10},
  summaryDetails:{display:'flex',flexDirection:'column',gap:12,minWidth:0},
  name:{fontSize:20,fontWeight:600,margin:0,overflowWrap:'anywhere'},
  previewGrid:{display:'grid',gridTemplateColumns:{default:'minmax(0, 7fr) minmax(0, 5fr)','@container (max-width: 700px)':'minmax(0, 1fr)'},gap:24,alignItems:'start'},
  column:{display:'flex',flexDirection:'column',gap:16,minWidth:0},
  panel:{minWidth:0,backgroundColor:theme['--canvas'],border:`1px solid ${theme['--border']}`,borderRadius:theme['--radius'],overflow:'hidden'},
  panelHeading:{display:'flex',alignItems:'center',justifyContent:'space-between',gap:8,padding:16,borderBottom:`1px solid ${theme['--border']}`},
  panelTitle:{fontSize:14,fontWeight:600,margin:0},
  panelBody:{padding:16,overflowWrap:'anywhere'},
  promptCode:{maxWidth:'100%',overflowX:'auto',padding:12,backgroundColor:theme['--sidebar'],borderRadius:theme['--radius'],fontSize:12,lineHeight:1.7},
  facts:{display:'grid',gridTemplateColumns:'auto minmax(0, 1fr)',gap:12,fontSize:12,margin:0},
  factValue:{margin:0,overflowWrap:'anywhere'},
  note:{fontSize:12,color:theme['--muted'],lineHeight:1.7,marginTop:12,marginBottom:0},
  toolList:{display:'flex',flexDirection:'column',gap:12,padding:0,margin:0,listStyleType:'none'},
  toolEntry:{display:'flex',flexDirection:'column',gap:6,minWidth:0},
  toolName:{fontSize:12,fontWeight:600},
  message:{padding:24,color:theme['--muted'],fontSize:13,lineHeight:1.7},
  dialogCopy:{overflowWrap:'anywhere',lineHeight:1.6},
  dialogActions:{display:'flex',justifyContent:'flex-end',gap:8,marginTop:16},
  mobileHidden:{display:{default:null,'@media (max-width: 767px)':'none'}},
  mobileOnly:{display:{default:'none','@media (max-width: 767px)':'inline-flex'}},
});

const toolKindLabels:Record<NonNullable<ToolPreview['kind']>,string>={native:'本地函数',http:'HTTP',python:'Python 脚本',mcp:'MCP'};

function matchesAgentSearch(agent:AgentPreview,needle:string) {
  return `${agent.name}\n${agent.description}`.toLocaleLowerCase().includes(needle);
}

function AgentTags({agent,isDefault}:{agent:AgentPreview;isDefault:boolean}) {
  return <div {...stylex.props(styles.tags)}>
    <span {...stylex.props(styles.tag)}>{agent.is_builtin ? '内置智能体' : '自建智能体'}</span>
    <span {...stylex.props(styles.tag)}>{agent.is_enabled ? '已启用' : '已停用'}</span>
    {isDefault && <span {...stylex.props(styles.tag,styles.defaultTag)}>默认智能体</span>}
  </div>;
}

function AgentDetails({agent,isDefault,onOpenToolLibrary}:{agent:AgentPreview;isDefault:boolean;onOpenToolLibrary?:()=>void}) {
  const hasPrompt=Boolean(agent.system_prompt?.trim());
  return <div {...stylex.props(styles.body)}>
    <section {...stylex.props(styles.summary)} aria-label="智能体概览">
      <span {...stylex.props(styles.avatar)} aria-hidden="true">{agent.icon || <Robot/>}</span>
      <div {...stylex.props(styles.summaryDetails)}>
        <h1 {...stylex.props(styles.name)}>{agent.name}</h1>
        <p {...stylex.props(styles.description)}>{agent.description || '未设置说明'}</p>
        <AgentTags agent={agent} isDefault={isDefault}/>
      </div>
    </section>
    <div {...stylex.props(styles.previewGrid)}>
      <section {...stylex.props(styles.panel)} aria-label="系统指令">
        <header {...stylex.props(styles.panelHeading)}><h2 {...stylex.props(styles.panelTitle)}>系统指令</h2>
          {hasPrompt && <CopyContent text={agent.system_prompt!} label="复制系统指令"/>}</header>
        <div {...stylex.props(styles.panelBody)}>{hasPrompt
          ? <div className="message-text"><ReactMarkdown remarkPlugins={[remarkGfm]} components={{a:({children})=><span>{children}</span>,img:()=>null,pre:({children})=><pre {...stylex.props(styles.promptCode)} tabIndex={0}>{children}</pre>,table:({children})=><div className="markdown-table" tabIndex={0}><table>{children}</table></div>}}>{agent.system_prompt}</ReactMarkdown></div>
          : <p {...stylex.props(styles.description)}>未设置系统指令</p>}</div>
      </section>
      <div {...stylex.props(styles.column)}>
        <section {...stylex.props(styles.panel)} aria-label="模型配置">
          <header {...stylex.props(styles.panelHeading)}><h2 {...stylex.props(styles.panelTitle)}>模型配置</h2></header>
          <div {...stylex.props(styles.panelBody)}><dl {...stylex.props(styles.facts)}>
            <dt>服务提供商</dt><dd {...stylex.props(styles.factValue)}>{agent.model_provider}</dd>
            <dt>生效模型</dt><dd {...stylex.props(styles.factValue)}><code>{agent.model_name}</code></dd>
          </dl><p {...stylex.props(styles.note)}>服务提供商、连接地址与凭证统一使用全局配置。</p></div>
        </section>
        <section {...stylex.props(styles.panel)} aria-label="普通工具">
          <header {...stylex.props(styles.panelHeading)}><h2 {...stylex.props(styles.panelTitle)}>普通工具 · {agent.tools.length}</h2></header>
          <div {...stylex.props(styles.panelBody)}>{agent.tools.length
            ? <ul {...stylex.props(styles.toolList)}>{agent.tools.map(tool=><li key={`${tool.catalog}:${tool.id}`} {...stylex.props(styles.toolEntry)}>
              <code {...stylex.props(styles.toolName)}>{tool.name}</code>
              {tool.display_name&&tool.display_name!==tool.name&&<span>{tool.display_name}</span>}
              <div {...stylex.props(styles.tags)} aria-label={`${tool.name} 的分类`}>
                <span {...stylex.props(styles.tag)}>{tool.catalog==='runtime' ? '运行时目录' : '工具库'}</span>
                {tool.kind && <span {...stylex.props(styles.tag)}>{toolKindLabels[tool.kind]}</span>}
                {tool.tags.map(tag=><span key={tag} {...stylex.props(styles.tag)}>{tag}</span>)}
              </div>
              {tool.unavailable_reason && <p {...stylex.props(styles.note)}>{tool.unavailable_reason}</p>}
            </li>)}</ul>
            : <p {...stylex.props(styles.description)}>未选择普通工具</p>}
            {agent.tools.some(tool=>tool.unavailable_reason)&&onOpenToolLibrary&&<Button variant="outline" onClick={onOpenToolLibrary}>前往工具库处理</Button>}</div>
        </section>
        <section {...stylex.props(styles.panel)} aria-label="固定子智能体委派">
          <header {...stylex.props(styles.panelHeading)}><h2 {...stylex.props(styles.panelTitle)}>固定子智能体委派</h2></header>
          <div {...stylex.props(styles.panelBody)}><span>general / bash</span> · {agent.delegation_enabled ? '已开启' : '未开启'}<p>开启后可使用子类型独立配置的工具，沿用全局审批。</p></div>
        </section>
        <section {...stylex.props(styles.panel)} aria-label="全局运行信息">
          <header {...stylex.props(styles.panelHeading)}><h2 {...stylex.props(styles.panelTitle)}>全局运行信息</h2></header>
          <div {...stylex.props(styles.panelBody)}><dl {...stylex.props(styles.facts)}>
            <dt>工具审批</dt><dd {...stylex.props(styles.factValue)}>{agent.approval_tools.length ? `${agent.approval_tools.join('、')} 需批准或拒绝` : '未设置需审批工具'}</dd>
            <dt>Goal 自动续跑</dt><dd {...stylex.props(styles.factValue)}>最多 {agent.goal_max_continuations} 次</dd>
          </dl><p {...stylex.props(styles.note)}>沿用全局审批策略；Goal 次数仅用于 /goal 自动续跑。</p></div>
        </section>
      </div>
    </div>
  </div>;
}

type ManagementSession=Pick<BackendSession,'listAgents'> & Partial<AgentEditorSession & Pick<BackendSession,'deleteAgent'>>;
type EditorState=AgentConfigurationRead & {preview:AgentPreview;sourceAgentId?:string};
type AgentDeleteConfirmation = {agentId:string; name:string; version:string};
export function AgentsWorkspace({session,onNavigation,onOpenToolLibrary,onAgentDeletionObserved,pendingAgentDeletions,exitGuard,ref}:{session:ManagementSession | null;onNavigation?:()=>void;onOpenToolLibrary?:()=>void;onAgentDeletionObserved?:(agentId:string,isDeleted:boolean)=>void;pendingAgentDeletions?:Set<string>;exitGuard?:WorkspaceExitGuard;ref?:Ref<AgentEditorHandle>}) {
  const editorRef=useRef<AgentEditorHandle>(null);
  const editorRequestId=useRef(0);
  const [editor,setEditor]=useState<EditorState|null>(null);
  const [editorError,setEditorError]=useState<string|null>(null);
  const currentSession=useRef(session);currentSession.current=session;
  const previewedAgentIdRef=useRef<string|null>(null);
  useImperativeHandle(ref,()=>({requestLeave:(onLeave,onStay)=>{
    if(editorRef.current)editorRef.current.requestLeave(onLeave,onStay);
    else onLeave();
  }}));
  const cleanupRequest=useRef<{session:ManagementSession; completion:Promise<void>}|null>(null);
  const [cleanupResult,setCleanupResult]=useState<{session:ManagementSession;error:string|null}|null>(null);
  const [cleanupRetry,setCleanupRetry]=useState(0);
  useEffect(()=>{
    if(!session?.closeRemainingAgentTests)return;
    let isCurrent=true;
    if(cleanupRequest.current?.session!==session){
      cleanupRequest.current={session,completion:session.closeRemainingAgentTests()};
    }
    void cleanupRequest.current.completion.then(
      ()=>{if(isCurrent)setCleanupResult({session,error:null});},
      failure=>{if(isCurrent)setCleanupResult({session,error:`清理上次测试失败：${String(failure)}`});},
    );
    return()=>{isCurrent=false;};
  },[session,cleanupRetry]);
  const currentCleanup=cleanupResult?.session===session?cleanupResult:null;
  const testCleanup=session?.closeRemainingAgentTests&&(!currentCleanup||currentCleanup.error)?{
    error:currentCleanup?.error,
    onRetry:()=>{
      cleanupRequest.current=null;
      setCleanupResult(null);
      setCleanupRetry(attempt=>attempt+1);
    },
  }:undefined;
  const [catalog,setCatalog]=useState<AgentCatalog | null>(null);
  const [selectedId,setSelectedId]=useState<string | null>(null);
  const [query,setQuery]=useState('');
  const [hideDisabled,setHideDisabled]=useState(false);
  const [error,setError]=useState<string | null>(null);
  const [isLoading,setIsLoading]=useState(true);
  const [reload,setReload]=useState(0);
  const [isListVisible,setIsListVisible]=useState(true);
  const [deleteConfirmation,setDeleteConfirmation]=useState<AgentDeleteConfirmation|null>(null);
  const localDeletionChecks = useMemo(() => new Set<string>(), [session]);
  const deletionsToVerify = pendingAgentDeletions ?? localDeletionChecks;
  function applyCatalog(nextCatalog:AgentCatalog) {
    for(const agentId of deletionsToVerify) {
      const isDeleted=!nextCatalog.data.some(agent=>agent.id===agentId);
      onAgentDeletionObserved?.(agentId,isDeleted);
      if(isDeleted)deletionsToVerify.delete(agentId);
    }
    setCatalog(nextCatalog);
    setSelectedId(id=>id&&!nextCatalog.data.some(agent=>agent.id===id)?nextCatalog.default_agent_id:id);
  }
  const actions=useAgentActions(session,applyCatalog);
  const isActionBlocked=actions.isPending||actions.requiresRefresh;
  const isEditorBlocked=isActionBlocked||Boolean(exitGuard&&exitGuard.status!=='ready');
  useEffect(()=>{
    const controller=new AbortController();
    editorRequestId.current++;
    setDeleteConfirmation(null);
    setEditor(null);setEditorError(null);setCatalog(null);setSelectedId(null);setError(null);setIsLoading(Boolean(session));setIsListVisible(true);
    if (session) void session.listAgents(controller.signal).then(result=>{
      if(controller.signal.aborted)return;
      applyCatalog(result);setSelectedId(result.default_agent_id);setIsListVisible(!result.default_agent_id);setIsLoading(false);
    }).catch(failure=>{
      if(controller.signal.aborted)return;
      setError(`读取智能体失败：${failure instanceof Error ? failure.message : String(failure)}`);setIsLoading(false);
    });
    return ()=>{controller.abort();editorRequestId.current++;};
  },[session,reload]);
  const needle=query.trim().toLocaleLowerCase();
  const orderedAgents=[...(catalog?.data ?? [])].sort(
    (left,right)=>Number(right.id===catalog?.default_agent_id)-Number(left.id===catalog?.default_agent_id),
  );
  const categoryAgents=orderedAgents.filter(agent=>!hideDisabled||agent.is_enabled);
  const matches=categoryAgents.filter(agent=>matchesAgentSearch(agent,needle));
  const selectedAgent=matches.find(agent=>agent.id===selectedId)??(needle||hideDisabled?matches[0]:undefined);
  previewedAgentIdRef.current=selectedAgent?.id??null;
  function changeFilters(nextQuery:string,nextHideDisabled:boolean) {
    const nextNeedle=nextQuery.trim().toLocaleLowerCase();
    const visible=orderedAgents.filter(agent=>(!nextHideDisabled||agent.is_enabled)&&matchesAgentSearch(agent,nextNeedle));
    setSelectedId(current=>visible.some(agent=>agent.id===current)?current:visible[0]?.id??null);
    setQuery(nextQuery);setHideDisabled(nextHideDisabled);setEditorError(null);
  }
  function confirmAgentDeletion() {
    if(!deleteConfirmation||!session?.deleteAgent||isActionBlocked)return;
    const {agentId,version}=deleteConfirmation;
    setDeleteConfirmation(null);
    editorRequestId.current++;
    void actions.performAction(async()=>{
      try {
        await session.deleteAgent!(agentId,version);
      } catch(failure) {
        if(currentSession.current===session)deletionsToVerify.add(agentId);
        throw failure;
      }
      if(currentSession.current!==session)return;
      deletionsToVerify.delete(agentId);
      onAgentDeletionObserved?.(agentId,true);
      setCatalog(current=>current?{...current,data:current.data.filter(agent=>agent.id!==agentId)}:current);
      setSelectedId(current=>current===agentId?catalog?.default_agent_id??null:current);
    },'智能体已删除。');
  }
  async function openEditor() {
    if(isEditorBlocked||!session?.getAgent||!selectedAgent)return;
    const selectedSession=session,agentId=selectedAgent.id,requestId=++editorRequestId.current;
    try {const result=await session.getAgent(agentId);if(editorRequestId.current===requestId&&currentSession.current===selectedSession&&previewedAgentIdRef.current===agentId){setEditorError(null);setEditor({...result,preview:result.data??selectedAgent});}}
    catch(failure){if(editorRequestId.current===requestId&&currentSession.current===selectedSession&&previewedAgentIdRef.current===agentId)setEditorError(`读取配置失败：${String(failure)}`);}
  }
  async function openNewEditor(source?:AgentPreview) {
    if(isEditorBlocked||!session?.getAgent||!session.createAgent)return;
    const selectedSession=session,previousId=previewedAgentIdRef.current,requestId=++editorRequestId.current;
    try {
      const result=await session.getAgent(source?.id??'builtin-assistant');
      if(editorRequestId.current!==requestId||currentSession.current!==selectedSession||previewedAgentIdRef.current!==previousId)return;
      const configuration=source?{...result.configuration,id:'',is_builtin:false,name:`${result.configuration.name.slice(0,117)} 副本`}
        :{...result.configuration,id:'',name:'新智能体',icon:'🤖',description:'',system_prompt:'You are a helpful assistant.',model_name:null,tools:[],delegation_enabled:false,is_builtin:false,is_enabled:true,is_deleted:false};
      const templatePreview=result.data??source??catalog?.data[0];
      if(!templatePreview)throw new Error('无法读取智能体预览');
      const preview={...templatePreview,...configuration,tools:source?templatePreview.tools:[],model_name:configuration.model_name??result.global_model_name};
      setEditorError(null);setEditor({...result,configuration,preview,sourceAgentId:source?.id});
    } catch(failure){if(editorRequestId.current===requestId&&currentSession.current===selectedSession&&previewedAgentIdRef.current===previousId)setEditorError(`读取新建配置失败：${String(failure)}`);}
  }
  function exitEditor() {
    setEditor(null);setIsListVisible(!selectedAgent);
    if(!session)return;
    const selectedSession=session,requestId=++editorRequestId.current;
    void session.listAgents().then(result=>{if(currentSession.current===selectedSession&&editorRequestId.current===requestId){applyCatalog(result);setEditorError(null);}}).catch(failure=>{if(currentSession.current===selectedSession&&editorRequestId.current===requestId)setEditorError(`预览读取失败，现有内容可能已过期：${String(failure)}`);});
  }
  if(editor&&session?.getAgent&&session.saveAgent)return <AgentEditor ref={editorRef} session={session as AgentEditorSession} initial={editor} preview={editor.preview} sourceAgentId={editor.sourceAgentId} defaultAgentId={catalog?.default_agent_id??null} onCatalogChanged={catalog=>{if(currentSession.current===session)setCatalog(catalog);}} onOpenToolLibrary={onOpenToolLibrary} onExit={exitEditor} testCleanup={testCleanup} onSaved={async result=>{
    if(currentSession.current!==session)return;
    const tools=result.configuration.tools.map(reference=>editor.preview.tools.find(tool=>hasSameToolIdentity(tool,reference))??{...reference,kind:null,tags:[],unavailable_reason:null});
    const preview={...editor.preview,...result.configuration,tools,model_name:result.configuration.model_name??result.global_model_name};
    setEditor(current=>current?{...current,...result,preview}:current);setSelectedId(result.configuration.id);
    if(!matchesAgentSearch(preview,needle))setQuery('');
    if(!preview.is_enabled)setHideDisabled(false);
    setCatalog(current=>current?{...current,version:result.version,default_agent_id:result.default_agent_id??current.default_agent_id,data:current.data.some(agent=>agent.id===result.configuration.id)?current.data.map(agent=>agent.id===result.configuration.id?preview:agent):[...current.data,preview]}:current);
  }}/>;
  return <div {...stylex.props(styles.workspace)}>
    <aside {...stylex.props(styles.library,!isListVisible && styles.mobileHidden)} aria-label="智能体列表">
      <header {...stylex.props(styles.libraryHeader)}>
        <h2 {...stylex.props(styles.heading)}>{onNavigation && <Button variant="ghost" size="icon-sm" xstyle={styles.mobileOnly} aria-label="打开菜单" onClick={onNavigation}><List/></Button>}智能体</h2>
        {session?.createAgent&&<Button disabled={isLoading||!catalog||isEditorBlocked} onClick={()=>void openNewEditor()}>新建智能体</Button>}
        {exitGuard?.status==='connecting'&&<p role="status">正在连接桌面退出确认…</p>}
        {exitGuard?.status==='failed'&&<div><p role="alert">无法连接桌面退出确认。</p><Button variant="outline" onClick={exitGuard.reconnect}>重试连接</Button></div>}
        <Input type="search" aria-label="搜索智能体" placeholder="搜索名称或说明…" value={query} onChange={event=>changeFilters(event.target.value,hideDisabled)}/>
        <div role="group" aria-label="智能体分类" {...stylex.props(styles.categories)}><span {...stylex.props(styles.category)}>全部{catalog&&` (${categoryAgents.length})`}</span></div>
        <FilterSwitch label="隐藏禁用智能体" checked={hideDisabled} onCheckedChange={isChecked=>changeFilters(query,isChecked)}/>
      </header>
      {isLoading && <p {...stylex.props(styles.message)} role="status">正在读取智能体…</p>}
      {!session && <p {...stylex.props(styles.message)} role="status">连接后端后查看已保存智能体。</p>}
      {error && <div {...stylex.props(styles.message)}><p role="alert">{error}</p><Button variant="outline" onClick={()=>setReload(value=>value+1)}>重试读取智能体</Button></div>}
      <ul {...stylex.props(styles.entries)} aria-label="已保存智能体">{matches.map(agent=><li key={agent.id}>
        <Button variant="ghost" xstyle={[styles.entry,selectedAgent?.id===agent.id && styles.selectedEntry]} aria-current={selectedAgent?.id===agent.id ? 'true' : undefined} onClick={()=>{editorRequestId.current++;setEditorError(null);setSelectedId(agent.id);setIsListVisible(false);}}>
          <strong {...stylex.props(styles.entryTitle)}><span aria-hidden="true">{agent.icon || '🤖'}</span>{agent.name}</strong>
          <span {...stylex.props(styles.description)}>{agent.description || '未设置说明'}</span>
          <AgentTags agent={agent} isDefault={agent.id===catalog?.default_agent_id}/>
        </Button>
        {session?.setAgentEnabled&&<Button variant="ghost" size="sm" aria-label={`${agent.is_enabled?'停用':'启用'}${agent.name}`} disabled={isActionBlocked||agent.id===catalog?.default_agent_id} title={agent.id===catalog?.default_agent_id?'请先切换默认智能体':undefined} onClick={()=>void actions.performAction(()=>session.setAgentEnabled!(agent.id,!agent.is_enabled,catalog!.version),agent.is_enabled?'智能体已停用。':'智能体已启用。')}>{agent.is_enabled?'停用':'启用'}</Button>}
      </li>)}</ul>
      {catalog && !catalog.data.length && <p {...stylex.props(styles.message)} role="status">暂无智能体。</p>}
      {catalog && catalog.data.length>0 && !matches.length && <p {...stylex.props(styles.message)} role="status">没有匹配的智能体。</p>}
      <footer {...stylex.props(styles.footer)}><span>{catalog ? `${catalog.data.filter(agent=>agent.is_enabled).length} / ${catalog.data.length} 项已启用` : '已保存配置'}</span>
        <Button variant="ghost" size="sm" disabled={isLoading || !session || isActionBlocked} onClick={()=>{setQuery('');setHideDisabled(false);setReload(value=>value+1);}}>刷新</Button></footer>
    </aside>
    <section {...stylex.props(styles.preview,isListVisible && styles.mobileHidden)} aria-label="智能体预览">
      <header {...stylex.props(styles.toolbar)}><Button variant="ghost" size="icon-sm" xstyle={styles.mobileOnly} aria-label="返回智能体列表" onClick={()=>setIsListVisible(true)}><ArrowLeft/></Button>{onNavigation&&<Button variant="ghost" size="icon-sm" xstyle={styles.mobileOnly} aria-label="打开菜单" onClick={onNavigation}><List/></Button>}<span {...stylex.props(styles.toolbarTitle)}>智能体 / {selectedAgent?.name || '选择智能体'}</span>{selectedAgent&&session?.getAgent&&session.saveAgent&&<Button variant="outline" disabled={isEditorBlocked} onClick={()=>void openEditor()}>编辑智能体</Button>}{selectedAgent&&session?.createAgent&&<Button variant="outline" disabled={isEditorBlocked} onClick={()=>void openNewEditor(selectedAgent)}>复制智能体</Button>}</header>
      {editorError&&<p {...stylex.props(styles.message)} role="alert">{editorError}</p>}
      {actions.error&&<p {...stylex.props(styles.message)} role="alert">{actions.error}</p>}
      {actions.notice&&<p {...stylex.props(styles.message)} role="status">{actions.notice}</p>}
      {actions.error&&<Button disabled={actions.isPending} onClick={()=>void actions.verifyResult()}>{actions.isResultUnknown?'核实操作结果':'读取最新状态'}</Button>}
      {selectedAgent&&catalog&&<div {...stylex.props(styles.tags,styles.previewActions)}>
        {session?.setDefaultAgent&&<Button variant="outline" disabled={isActionBlocked||!selectedAgent.is_enabled||selectedAgent.id===catalog.default_agent_id} title={!selectedAgent.is_enabled?'已停用的智能体不能设为默认':undefined} onClick={()=>void actions.performAction(()=>session.setDefaultAgent!(selectedAgent.id,catalog.version),'已设置默认智能体。')}>{selectedAgent.id===catalog.default_agent_id?'默认智能体':'设为默认智能体'}</Button>}
        {session?.setAgentEnabled&&<Button variant="outline" disabled={isActionBlocked||selectedAgent.id===catalog.default_agent_id} onClick={()=>void actions.performAction(()=>session.setAgentEnabled!(selectedAgent.id,!selectedAgent.is_enabled,catalog.version),selectedAgent.is_enabled?'智能体已停用。':'智能体已启用。')}>{selectedAgent.is_enabled?'停用智能体':'启用智能体'}</Button>}
        {session?.deleteAgent&&!selectedAgent.is_builtin&&<Button variant="outline" disabled={isActionBlocked||selectedAgent.id===catalog.default_agent_id} onClick={()=>setDeleteConfirmation({agentId:selectedAgent.id,name:selectedAgent.name,version:catalog.version})}>删除智能体</Button>}
        {selectedAgent.id===catalog.default_agent_id&&<p {...stylex.props(styles.note)}>默认智能体不能停用或删除，请先切换默认智能体。</p>}
        {!selectedAgent.is_enabled&&<p {...stylex.props(styles.note)}>已停用的智能体不能设为默认。</p>}
        {actions.isPending&&<p role="status">正在提交…</p>}
      </div>}
      {selectedAgent ? <AgentDetails agent={selectedAgent} isDefault={selectedAgent.id===catalog?.default_agent_id} onOpenToolLibrary={onOpenToolLibrary}/>
        : <p {...stylex.props(styles.message)}>{(needle||hideDisabled)&&!matches.length ? '调整搜索或筛选条件后可预览智能体。' : catalog?.default_agent_id===null ? '未指定默认智能体，请从列表选择。' : '选择智能体，查看已保存配置。'}</p>}
    </section>
    {deleteConfirmation&&<Overlay title="删除智能体" onClose={()=>setDeleteConfirmation(null)} initialFocus="[data-cancel-agent-deletion]">
      <p {...stylex.props(styles.dialogCopy)}>删除「{deleteConfirmation.name}」？历史会话仍可阅读。等待审批的任务会被取消。</p>
      <div {...stylex.props(styles.dialogActions)}>
        <Button variant="outline" data-cancel-agent-deletion onClick={()=>setDeleteConfirmation(null)}>取消</Button>
        <Button variant="destructive" disabled={isActionBlocked} onClick={confirmAgentDeletion}>确认删除</Button>
      </div>
    </Overlay>}
  </div>;
}
