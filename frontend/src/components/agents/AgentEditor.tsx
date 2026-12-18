import {useEffect,useImperativeHandle,useLayoutEffect,useRef,useState,type Ref} from 'react';
import * as stylex from '@stylexjs/stylex';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {ArrowLeft,FloppyDisk,Robot} from '@phosphor-icons/react';
import {BackendRequestError,type BackendSession} from '../../backend-client';
import {toAgentConfigurationDraft,type AgentCatalog,type AgentConfigurationRead,type AgentConfigurationDraft,type AgentPreview} from '../../agent-management';
import {hasSameToolIdentity,type ToolCatalogRead,type ToolPreview} from '../../tool-catalog';
import {useAgentActions} from './useAgentActions';
import {theme} from '../../theme.stylex';
import {Button} from '../ui/button';
import {Input} from '../ui/input';
import {Textarea} from '../ui/textarea';
import {Overlay} from '../Overlay';
import {AgentTestDrawer} from './AgentTestDrawer';
import type {AgentTestClient} from '../../agent-test-state';

const styles=stylex.create({
  editor:{display:'flex',flexDirection:'column',flexGrow:1,minWidth:0,minHeight:0,backgroundColor:theme['--sidebar'],position:'relative'},
  editingArea:{display:'flex',flexDirection:'column',containerType:'inline-size',flexGrow:1,minWidth:0,minHeight:0},
  toolbar:{display:'flex',alignItems:'center',gap:12,flexShrink:0,minHeight:48,paddingInline:20,backgroundColor:theme['--canvas'],borderBottom:`1px solid ${theme['--border']}`},
  spacer:{flexGrow:1},
  editorTitle:{minWidth:0,overflow:'hidden',textOverflow:'ellipsis',whiteSpace:'nowrap'},
  body:{display:'flex',flexDirection:'column',gap:24,width:'100%',maxWidth:1280,marginInline:'auto',padding:{default:24,'@media (max-width: 767px)':16},minHeight:0,flexGrow:1,overflow:{default:'hidden','@media (max-height: 700px)':'auto','@container (max-width: 879px)':'auto'}},
  profile:{display:'grid',gridTemplateColumns:{default:'92px minmax(0, 1fr) minmax(160px, 25%)','@container (max-width: 620px)':'92px minmax(0, 1fr)'},backgroundColor:theme['--canvas'],border:`1px solid ${theme['--border']}`,borderRadius:theme['--radius'],flexShrink:0},
  icon:{width:48,height:48,fontSize:24,padding:0,overflow:'hidden',alignSelf:'flex-start'},
  identityFields:{padding:20,paddingRight:0},
  fields:{display:'flex',flexDirection:'column',gap:12,minWidth:0,padding:20},
  profileOptions:{alignItems:'flex-start',padding:20,borderInlineStart:{default:`1px solid ${theme['--border']}`,'@container (max-width: 620px)':'none'},borderTop:{default:null,'@container (max-width: 620px)':`1px solid ${theme['--border']}`},gridColumn:{default:null,'@container (max-width: 620px)':'1 / -1'}},
  label:{display:'flex',flexDirection:'column',gap:8,fontSize:12,fontWeight:500,minWidth:0},
  grid:{display:'grid',gridTemplateColumns:{default:'minmax(0, 1fr) minmax(0, 1fr)','@container (max-width: 879px)':'minmax(0, 1fr)'},gap:24,minHeight:{default:0,'@media (max-height: 700px)':'auto','@container (max-width: 879px)':'auto'},flexGrow:1},
  column:{display:'flex',flexDirection:'column',gap:16,minWidth:0,minHeight:0,overflowY:{default:'auto','@media (max-height: 700px)':'visible','@container (max-width: 879px)':'visible'}},
  panel:{display:'flex',flexDirection:'column',flexShrink:0,gap:12,padding:20,backgroundColor:theme['--canvas'],border:`1px solid ${theme['--border']}`,borderRadius:theme['--radius'],minWidth:0},
  promptPanel:{flexGrow:1,minHeight:320},
  prompt:{flexGrow:1,minHeight:{default:240,'@media (max-height: 700px)':320,'@container (max-width: 879px)':320},resize:'none',fontFamily:'monospace',lineHeight:1.7},
  promptPreview:{overflowY:'auto',flexGrow:1,overflowWrap:'anywhere'},
  heading:{display:'flex',alignItems:'center',justifyContent:'space-between',gap:8},
  title:{fontSize:14,fontWeight:600,margin:0},
  note:{fontSize:12,color:theme['--muted'],lineHeight:1.7,margin:0,overflowWrap:'anywhere'},
  feedback:{fontSize:13,paddingInline:20,paddingBlock:8,margin:0,flexShrink:0},
  actions:{display:'flex',gap:8,padding:16,flexWrap:'wrap'},
  checkbox:{display:'flex',alignItems:'center',gap:8,fontSize:13},
  toolList:{display:'flex',flexDirection:'column',gap:12,padding:0,margin:0,listStyleType:'none'},
  toolEntry:{display:'flex',alignItems:'flex-start',justifyContent:'space-between',gap:8,minWidth:0},
  toolDetails:{display:'flex',flexDirection:'column',gap:4,minWidth:0,overflowWrap:'anywhere'},
  picker:{display:'flex',flexDirection:'column',gap:16,padding:20},
  pickerList:{maxHeight:'55vh',overflowY:'auto'},
  iconChoices:{display:'flex',flexWrap:'wrap',gap:8},
});
const agentIconChoices=[
  {label:'机器人',icon:'🤖'},{label:'罗盘',icon:'🧭'},{label:'电脑',icon:'💻'},
  {label:'书本',icon:'📚'},{label:'灯泡',icon:'💡'},{label:'魔棒',icon:'🪄'},
];
type AgentEditorLeaveRequest={onLeave:()=>void;onStay?:()=>void;phase:'requested'|'confirming'|'closing'|'failed'};
export interface AgentEditorHandle {requestLeave:(onLeave:()=>void,onStay?:()=>void)=>void}
export type AgentEditorSession=Pick<BackendSession,'getAgent'|'saveAgent'|'listAgents'> & Partial<AgentTestClient> & Partial<Pick<BackendSession,'createAgent'|'setDefaultAgent'|'setAgentEnabled'|'listTools'>>;

export function AgentEditor({session,initial,preview,sourceAgentId,defaultAgentId,onCatalogChanged,onSaved,onExit,onOpenToolLibrary,testCleanup,ref}:{
  session:AgentEditorSession;initial:AgentConfigurationRead;preview:AgentPreview;
  sourceAgentId?:string;
  onSaved:(configuration:AgentConfigurationRead)=>Promise<void>;onExit:()=>void;ref?:Ref<AgentEditorHandle>;
  defaultAgentId:string|null;onCatalogChanged:(catalog:AgentCatalog)=>void;
  onOpenToolLibrary?:()=>void;
  testCleanup?:{error?:string|null;onRetry:()=>void};
}) {
  const [draft,setDraft]=useState<AgentConfigurationDraft>(()=>toAgentConfigurationDraft(initial.configuration));
  const [savedDraft,setSavedDraft]=useState(()=>toAgentConfigurationDraft(initial.configuration));
  const [version,setVersion]=useState(initial.version);
  const [toolCatalog,setToolCatalog]=useState<ToolCatalogRead|null>(null);
  const [toolError,setToolError]=useState<string|null>(null);
  const [isToolPickerOpen,setToolPickerOpen]=useState(false);
  const [iconDraft,setIconDraft]=useState<string|null>(null);
  const testDrawerRegion=useRef<HTMLElement|null>(null);
  const [isToolLoading,setToolLoading]=useState(false);
  const [toolReload,setToolReload]=useState(0);
  const [toolQuery,setToolQuery]=useState('');
  useEffect(()=>{
    if(!session.listTools)return;
    const controller=new AbortController();setToolLoading(true);setToolError(null);
    void session.listTools(controller.signal).then(catalog=>{
      if(!controller.signal.aborted){setToolCatalog(catalog);setToolLoading(false);}
    }).catch(failure=>{if(!controller.signal.aborted){setToolError(`读取工具目录失败：${String(failure)}`);setToolLoading(false);}});
    return()=>controller.abort();
  },[session,isToolPickerOpen,toolReload]);
  function describeTool(reference:AgentConfigurationDraft['tools'][number]):ToolPreview {
    const matchesToolReferenceFn=(tool:ToolPreview)=>hasSameToolIdentity(tool,reference);
    const option=toolCatalog?.data.find(matchesToolReferenceFn);
    if(option)return option;
    const previousToolPreview=preview.tools.find(matchesToolReferenceFn);
    if(!toolCatalog)return previousToolPreview??{...reference,kind:null,tags:[],unavailable_reason:'工具状态尚未读取'};
    return {...reference,kind:previousToolPreview?.kind??null,tags:previousToolPreview?.tags??[],unavailable_reason:reference.catalog==='tool_library'?(toolCatalog.unavailable_reason??'工具已删除'):'内置工具不存在'};
  }
  const selectedTools=draft.tools.map(describeTool);
  const selectableTools=[...(toolCatalog?.data??[]),...selectedTools.filter(selectedToolPreview=>!toolCatalog?.data.some(tool=>hasSameToolIdentity(tool,selectedToolPreview)))];
  const actions=useAgentActions(session,async catalog=>{
    const latest=await session.getAgent(savedAgentId);
    if(latest.version!==catalog.version)throw new Error('配置在刷新时再次变化，请重新读取。');
    if(!isDirty){
      setDraft(toAgentConfigurationDraft(latest.configuration));setSavedDraft(toAgentConfigurationDraft(latest.configuration));setVersion(latest.version);
      await onSaved(latest);
    }
    onCatalogChanged(catalog);
  });
  const [savedAgentId,setSavedAgentId]=useState(initial.configuration.id);
  const closeTestRef=useRef<()=>Promise<void>>(async()=>{});
  const leaveRequestRef=useRef<AgentEditorLeaveRequest|null>(null);
  const [leaveRequest,setLeaveRequest]=useState<AgentEditorLeaveRequest|null>(null);
  const [testCloseError,setTestCloseError]=useState<string|null>(null);
  const isEndingTest=leaveRequest?.phase==='closing';
  function updateLeaveRequest(request:AgentEditorLeaveRequest|null) {
    leaveRequestRef.current=request;
    setLeaveRequest(request);
  }
  useLayoutEffect(()=>()=>{
    leaveRequestRef.current?.onStay?.();
    leaveRequestRef.current=null;
  },[]);
  async function leaveEditor(request:AgentEditorLeaveRequest) {
    const closingRequest:AgentEditorLeaveRequest={...request,phase:'closing'};
    updateLeaveRequest(closingRequest);
    setTestCloseError(null);
    try {await closeTestRef.current();}
    catch(failure){
      if(leaveRequestRef.current!==closingRequest)return;
      setTestCloseError(`结束测试失败：${String(failure)}`);
      updateLeaveRequest({...request,phase:'failed'});
      return;
    }
    if(leaveRequestRef.current!==closingRequest)return;
    updateLeaveRequest(null);
    request.onLeave();
  }
  const isDefault=savedAgentId===defaultAgentId;
  const isNew=!savedAgentId;
  const [isSaving,setIsSaving]=useState(false);
  const isBusy=isSaving||actions.isPending||isEndingTest;
  const [isSaveResultUnknown,setSaveResultUnknown]=useState(false);
  const [error,setError]=useState<string|null>(null);
  const [creationError,setCreationError]=useState<string|null>(null);
  const [notice,setNotice]=useState<string|null>(null);
  const [isPromptPreview,setPromptPreview]=useState(false);
  const form=useRef<HTMLFormElement>(null);
  const isDirty=isNew||JSON.stringify(draft)!==JSON.stringify(savedDraft);
  const defaultBlockReason=isNew?'请先保存智能体':isDefault?'当前默认智能体':isDirty?'有未保存修改，请先保存':!draft.is_enabled?'已停用的智能体不能设为默认':null;
  function requestLeave(onLeave:()=>void,onStay?:()=>void) {
    if(leaveRequestRef.current){onStay?.();return;}
    updateLeaveRequest({onLeave,onStay,phase:'requested'});
  }
  function continueEditing() {
    if(isBusy)return;
    const request=leaveRequestRef.current;
    updateLeaveRequest(null);
    request?.onStay?.();
    setTestCloseError(null);
  }
  function dismissCreationError() {
    setCreationError(null);
    continueEditing();
  }
  useEffect(()=>{
    if(leaveRequest?.phase!=='requested'||isBusy||creationError)return;
    setToolPickerOpen(false);
    if(isDirty||isSaveResultUnknown||actions.requiresRefresh){
      updateLeaveRequest({...leaveRequest,phase:'confirming'});
    }else void leaveEditor(leaveRequest);
  },[leaveRequest,isBusy,creationError,isDirty,isSaveResultUnknown,actions.requiresRefresh]);
  useImperativeHandle(ref,()=>({requestLeave}));
  function updateDraftField<K extends keyof AgentConfigurationDraft>(field:K,value:AgentConfigurationDraft[K]) {
    if(leaveRequest?.phase==='failed')continueEditing();
    setDraft(current=>({...current,[field]:value}));setNotice(null);
  }
  async function acceptSaved(result:AgentConfigurationRead) {
    setSavedAgentId(result.configuration.id);setSavedDraft(toAgentConfigurationDraft(result.configuration));setVersion(result.version);setSaveResultUnknown(false);setError(null);setNotice('智能体已保存。');
    await onSaved(result);
  }
  async function saveAgentConfiguration():Promise<boolean> {
    if(isBusy||actions.requiresRefresh||isSaveResultUnknown||!form.current?.reportValidity())return false;
    if(!draft.name.trim()||draft.model_name!==null&&!draft.model_name.trim()){setError('名称与指定模型名称不能为空白。');return false;}
    setIsSaving(true);setError(null);setNotice(null);
    try {
      if(isNew){
        if(!session.createAgent)throw new Error('当前连接不支持创建智能体');
        const {agent_id}=await session.createAgent({configuration:draft,version,source_agent_id:sourceAgentId});
        setSavedAgentId(agent_id);
        try {await acceptSaved(await session.getAgent(agent_id));}
        catch(failure){setSaveResultUnknown(true);setError(`创建已成功，详情读取失败，请核实：${String(failure)}`);return false;}
      } else await acceptSaved(await session.saveAgent(savedAgentId,draft,version));
      return true;
    }
    catch(failure) {
      if(isNew){
        const message=`创建智能体失败：${failure instanceof Error?failure.message:String(failure)}`;
        setError(message);setCreationError(message);
        return false;
      }
      const rejected=failure instanceof BackendRequestError && [400,404,409,422].includes(failure.status);
      setSaveResultUnknown(!rejected);setError(`${rejected?'保存失败':'保存结果待核实'}：${failure instanceof Error?failure.message:String(failure)}`);return false;
    } finally {setIsSaving(false);}
  }
  async function verifySaveResult() {
    if(isBusy)return;setIsSaving(true);
    try {
      if(isNew){
        const latest=await session.getAgent('builtin-assistant');setVersion(latest.version);setError(null);setNotice('最新配置已读取，草稿已保留；请核对列表后再保存。');
        return;
      }
      const result=await session.getAgent(savedAgentId);
      if(JSON.stringify(toAgentConfigurationDraft(result.configuration))===JSON.stringify(draft))await acceptSaved(result);
      else {setSavedDraft(toAgentConfigurationDraft(result.configuration));setSaveResultUnknown(false);setVersion(result.version);setError(null);setNotice('本次修改尚未保存，草稿已保留；请核对后再保存。');await onSaved(result);}
    } catch(failure){setError(`核实失败：${String(failure)}`);} finally{setIsSaving(false);}
  }
  return <section {...stylex.props(styles.editor)} aria-label="智能体编辑器">
    <div {...stylex.props(styles.editingArea)} onFocusCapture={event=>{
      const drawer=testDrawerRegion.current;
      if(!drawer)return;
      const focusedControl=event.target.getBoundingClientRect();
      const drawerBounds=drawer.getBoundingClientRect();
      if(focusedControl.left+focusedControl.width/2>=drawerBounds.left){
        drawer.focus({preventScroll:true});
      }
    }}>
    <header {...stylex.props(styles.toolbar)}><Button variant="ghost" disabled={isBusy} onClick={()=>requestLeave(onExit)}><ArrowLeft/>{isNew?'取消新建':'返回预览'}</Button><strong {...stylex.props(styles.editorTitle)} title={draft.name}>{draft.name}</strong><span {...stylex.props(styles.spacer)}/>{isDirty&&<span {...stylex.props(styles.note)}>未保存</span>}<Button disabled={isBusy||isSaveResultUnknown||actions.requiresRefresh} onClick={()=>void saveAgentConfiguration()}><FloppyDisk/>{isSaving?'正在保存…':'保存智能体'}</Button></header>
    {error&&!creationError&&<p {...stylex.props(styles.feedback)} role="alert">{error}</p>}
    {notice&&<p {...stylex.props(styles.feedback)} role="status">{notice}</p>}
    {actions.error&&<p {...stylex.props(styles.feedback)} role="alert">{actions.error}</p>}
    {actions.notice&&<p {...stylex.props(styles.feedback)} role="status">{actions.notice}</p>}
    {actions.error&&<div {...stylex.props(styles.feedback)}><Button disabled={actions.isPending} onClick={()=>void actions.verifyResult()}>{actions.isResultUnknown?'核实操作结果':'读取最新状态'}</Button></div>}
    {(isSaveResultUnknown||error)&&<div {...stylex.props(styles.feedback)}><Button disabled={isBusy} onClick={()=>void verifySaveResult()}>{isSaveResultUnknown?'核实保存结果':'读取最新配置'}</Button></div>}
    <form ref={form} {...stylex.props(styles.body)} onSubmit={event=>{event.preventDefault();void saveAgentConfiguration();}}>
      <section {...stylex.props(styles.profile)} aria-label="基础资料">
        <div {...stylex.props(styles.label,styles.identityFields)}>图标
          <Button type="button" variant="outline" aria-label="选择智能体图标" aria-haspopup="dialog" xstyle={styles.icon}
            disabled={isBusy} onClick={()=>setIconDraft(draft.icon??'')}>{draft.icon||<Robot/>}</Button>
        </div>
        <div {...stylex.props(styles.fields)}><label {...stylex.props(styles.label)}>名称<Input aria-label="名称" required maxLength={120} value={draft.name} disabled={isBusy} onChange={event=>updateDraftField('name',event.target.value)}/></label><label {...stylex.props(styles.label)}>说明<Textarea aria-label="说明" rows={2} value={draft.description} disabled={isBusy} onChange={event=>updateDraftField('description',event.target.value)}/></label></div>
        <div {...stylex.props(styles.label,styles.profileOptions)}>
          <label {...stylex.props(styles.checkbox)}><input type="checkbox" role="switch" aria-label="启用智能体" checked={draft.is_enabled} disabled={isBusy||isDefault} onChange={event=>updateDraftField('is_enabled',event.target.checked)}/>启用智能体</label>
          {isDefault&&<p {...stylex.props(styles.note)}>默认智能体不能停用或删除，请先切换默认智能体。</p>}
          <Button type="button" variant="outline" disabled={isBusy||actions.requiresRefresh||isSaveResultUnknown||Boolean(defaultBlockReason)||!session.setDefaultAgent} onClick={()=>void actions.performAction(()=>session.setDefaultAgent!(savedAgentId,version),'已设置默认智能体。')}>{isDefault?'默认智能体':'设为默认智能体'}</Button>
          {defaultBlockReason&&!isDefault&&<p {...stylex.props(styles.note)}>{defaultBlockReason}</p>}
          {actions.isPending&&<p role="status">正在设置默认…</p>}
        </div>
      </section>
      <div {...stylex.props(styles.grid)}>
        <div {...stylex.props(styles.column)}><section {...stylex.props(styles.panel,styles.promptPanel)} aria-label="编辑系统指令"><div {...stylex.props(styles.heading)}><h2 {...stylex.props(styles.title)}>系统指令</h2><Button type="button" variant="ghost" size="sm" onClick={()=>setPromptPreview(value=>!value)}>{isPromptPreview?'编辑原文':'预览 Markdown'}</Button></div>
          {isPromptPreview?<div {...stylex.props(styles.promptPreview)}><div className="message-text"><ReactMarkdown remarkPlugins={[remarkGfm]}>{draft.system_prompt||'未设置系统指令'}</ReactMarkdown></div></div>:<Textarea aria-label="系统指令" xstyle={styles.prompt} value={draft.system_prompt??''} disabled={isBusy} placeholder="可留空，不添加主系统指令" onChange={event=>updateDraftField('system_prompt',event.target.value)}/>}
          <p {...stylex.props(styles.note)}>Markdown 原文 · 留空表示不添加主系统指令。</p>
        </section></div>
        <div {...stylex.props(styles.column)}>
          <section {...stylex.props(styles.panel)} aria-label="编辑模型"><h2 {...stylex.props(styles.title)}>模型</h2><label {...stylex.props(styles.checkbox)}><input type="checkbox" checked={draft.model_name===null} disabled={isBusy} onChange={event=>updateDraftField('model_name',event.target.checked?null:preview.model_name)}/>继承全局模型</label>{draft.model_name!==null&&<label {...stylex.props(styles.label)}>模型名称<Input aria-label="模型名称" required value={draft.model_name} disabled={isBusy} onChange={event=>updateDraftField('model_name',event.target.value)}/></label>}<p {...stylex.props(styles.note)}>{preview.model_provider} / {draft.model_name??initial.global_model_name}</p>
            <label {...stylex.props(styles.checkbox)}>
              <input type="checkbox" role="switch" checked={draft.auto_compaction_enabled} disabled={isBusy} onChange={event=>updateDraftField('auto_compaction_enabled',event.target.checked)}/>
              自动压缩上下文
            </label>
            <p {...stylex.props(styles.note)}>接近模型输入上限时，自动将较早的消息整理成摘要。聊天记录会完整保留。关闭后仍会使用已有摘要。</p>
          </section>
          <section {...stylex.props(styles.panel)} aria-label="已选工具"><div {...stylex.props(styles.heading)}><h2 {...stylex.props(styles.title)}>普通工具 · {draft.tools.length}</h2><Button type="button" variant="outline" disabled={isBusy||!session.listTools} onClick={()=>setToolPickerOpen(true)}>选择工具</Button></div>
            {selectedTools.length?<ul {...stylex.props(styles.toolList)}>{selectedTools.map(tool=><li key={`${tool.catalog}:${tool.id}`} {...stylex.props(styles.toolEntry)}><div {...stylex.props(styles.toolDetails)}><strong>{tool.display_name??tool.name}</strong><code>{tool.name}</code>{tool.unavailable_reason&&<p {...stylex.props(styles.note)}>{tool.unavailable_reason}</p>}</div><Button type="button" variant="ghost" size="sm" aria-label={`移除 ${tool.name}`} disabled={isBusy} onClick={()=>updateDraftField('tools',draft.tools.filter(reference=>!hasSameToolIdentity(reference,tool)))}>移除</Button></li>)}</ul>:<p {...stylex.props(styles.note)}>未选择普通工具</p>}
            <p {...stylex.props(styles.note)}>从内置工具和工具库中选择。失效引用可保存，执行前需修复。</p>
            {selectedTools.some(tool=>tool.unavailable_reason)&&onOpenToolLibrary&&<Button type="button" variant="outline" disabled={isBusy} onClick={onOpenToolLibrary}>前往工具库处理</Button>}
            {toolError&&<p role="alert">{toolError}</p>}
          </section>
          <section {...stylex.props(styles.panel)}><h2 {...stylex.props(styles.title)}>固定子智能体委派</h2><label {...stylex.props(styles.checkbox)}><input type="checkbox" role="switch" aria-label="允许固定子智能体委派" checked={draft.delegation_enabled} disabled={isBusy} onChange={event=>updateDraftField('delegation_enabled',event.target.checked)}/>允许固定子智能体委派</label><p {...stylex.props(styles.note)}>general / bash · {draft.delegation_enabled?'已开启':'未开启'}。开启后可使用子类型独立配置的工具，沿用全局审批。修改保存后生效。</p></section>
          <section {...stylex.props(styles.panel)}><h2 {...stylex.props(styles.title)}>全局运行信息</h2><p {...stylex.props(styles.note)}>{preview.approval_tools.join('、')||'无'}：沿用全局审批。</p></section>
        </div>
      </div>
    </form>
    </div>
    {testCleanup?<div {...stylex.props(styles.feedback)}>
      {testCleanup.error?<><p role="alert">{testCleanup.error}</p><Button variant="outline" onClick={testCleanup.onRetry}>重试清理测试</Button></>:<p role="status">正在清理上次测试…</p>}
    </div>:<AgentTestDrawer session={session} draft={draft} onBindClose={closeTest=>{closeTestRef.current=closeTest;}} drawerRegionRef={testDrawerRegion} shouldCollapse={isToolPickerOpen||iconDraft!==null||leaveRequest!==null||Boolean(creationError)}/>}
    {isEndingTest&&<p role="status">正在结束测试…</p>}
    {leaveRequest?.phase==='failed'&&<div {...stylex.props(styles.feedback)}>
      <p role="alert">{testCloseError}</p>
      <Button variant="outline" disabled={isBusy} onClick={()=>void leaveEditor(leaveRequest)}>重试结束测试</Button>
      <Button variant="ghost" disabled={isBusy} onClick={continueEditing}>继续编辑</Button>
    </div>}
    {iconDraft!==null&&<Overlay title="选择智能体图标" onClose={()=>setIconDraft(null)}><div {...stylex.props(styles.picker)}>
      <div role="group" aria-label="预设图标" {...stylex.props(styles.iconChoices)}>{agentIconChoices.map(({icon,label})=>
        <Button key={icon} variant={iconDraft===icon?'default':'outline'} aria-pressed={iconDraft===icon} aria-label={label}
          size="icon" onClick={()=>setIconDraft(icon)}>{icon}</Button>,
      )}</div>
      <Input aria-label="自定义图标" value={iconDraft} maxLength={32} placeholder="输入 emoji，留空使用默认图标"
        onChange={event=>setIconDraft(event.target.value)}/>
      <Button onClick={()=>{updateDraftField('icon',iconDraft.trim()||null);setIconDraft(null);}}>完成选择</Button>
    </div></Overlay>}
    {isToolPickerOpen&&<Overlay title="选择工具" onClose={()=>setToolPickerOpen(false)}><div {...stylex.props(styles.picker)}>
      <Input type="search" aria-label="搜索工具" placeholder="搜索名称、调用名或标签…" value={toolQuery} onChange={event=>setToolQuery(event.target.value)}/>
      {isToolLoading&&<p role="status">正在读取工具目录…</p>}
      {toolCatalog?.unavailable_reason&&<p role="alert">{toolCatalog.unavailable_reason}</p>}
      {toolError&&<p role="alert">{toolError}</p>}
      <Button type="button" variant="ghost" disabled={isToolLoading} onClick={()=>setToolReload(value=>value+1)}>刷新工具目录</Button>
      <ul {...stylex.props(styles.toolList,styles.pickerList)} aria-label="可选工具">{selectableTools.filter(tool=>`${tool.name} ${tool.display_name??''} ${tool.tags.join(' ')}`.toLocaleLowerCase().includes(toolQuery.trim().toLocaleLowerCase())).map(tool=>{
        const isSelected=draft.tools.some(reference=>hasSameToolIdentity(reference,tool));
        return <li key={`${tool.catalog}:${tool.id}`}><label {...stylex.props(styles.checkbox)}><input type="checkbox" checked={isSelected} disabled={isBusy||!isSelected&&Boolean(tool.unavailable_reason)} onChange={event=>updateDraftField('tools',event.target.checked?[...draft.tools,{catalog:tool.catalog,id:tool.id,name:tool.name}]:draft.tools.filter(reference=>!hasSameToolIdentity(reference,tool)))}/><span {...stylex.props(styles.toolDetails)}><strong>{tool.display_name??tool.name}</strong><code>{tool.name}</code><span>{tool.catalog==='runtime'?'内置工具':'工具库'} · {tool.kind??'未知类型'}</span>{tool.connection_id&&<span>MCP 来源：{tool.connection_id} / {tool.remote_name}</span>}{tool.unavailable_reason&&<span>{tool.unavailable_reason}</span>}</span></label></li>;
      })}</ul>
      <Button type="button" onClick={()=>setToolPickerOpen(false)}>完成选择</Button>
    </div></Overlay>}
    {creationError&&<Overlay title="创建智能体失败" onClose={dismissCreationError}><p {...stylex.props(styles.feedback)} role="alert">{creationError}</p><div {...stylex.props(styles.actions)}><Button onClick={dismissCreationError}>继续编辑</Button></div></Overlay>}
    {leaveRequest?.phase==='confirming'&&!creationError&&<Overlay title="未保存的智能体配置" onClose={continueEditing}>
      <p {...stylex.props(styles.feedback)}>保存或放弃本次修改后离开。</p>
      <div {...stylex.props(styles.actions)}>
        <Button disabled={isBusy||isSaveResultUnknown||actions.requiresRefresh} onClick={()=>void saveAgentConfiguration().then(success=>{if(success)void leaveEditor(leaveRequest);})}>保存并离开</Button>
        <Button variant="outline" disabled={isBusy} onClick={()=>void leaveEditor(leaveRequest)}>放弃并离开</Button>
        <Button variant="ghost" disabled={isBusy} onClick={continueEditing}>继续编辑</Button>
      </div>
    </Overlay>}
  </section>;
}
