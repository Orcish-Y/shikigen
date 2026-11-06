import {useEffect,useRef,useState} from 'react';
import * as stylex from '@stylexjs/stylex';
import {CaretDown,Plus} from '@phosphor-icons/react';
import type {BackendSession} from '../../backend-client';
import type {AgentCatalog,AgentPreview} from '../../agent-management';
import {theme} from '../../theme.stylex';
import {Button} from '../ui/button';

const styles=stylex.create({
  root:{position:'relative',minWidth:0},
  buttons:{display:'flex',gap:2},
  menu:{position:'absolute',right:0,top:'100%',marginTop:6,width:260,maxWidth:'80vw',maxHeight:'60vh',overflowY:'auto',padding:6,zIndex:20,backgroundColor:theme['--canvas'],border:`1px solid ${theme['--border']}`,borderRadius:theme['--radius']},
  choice:{display:'flex',alignItems:'flex-start',gap:8,textAlign:'left',width:'100%',height:'auto',whiteSpace:'normal',padding:10},
  details:{display:'flex',flexDirection:'column',gap:4,minWidth:0,overflowWrap:'anywhere'},
  description:{fontSize:12,color:theme['--muted']},
  defaultTag:{fontSize:11,color:theme['--accent']},
  feedback:{padding:8,fontSize:12,whiteSpace:'normal',overflowWrap:'anywhere'},
});

export function NewConversationButton({session,disabled,onCreate,onManage}:{
  session:Pick<BackendSession,'listAgents'>|null;disabled:boolean;
  onCreate:(agent:AgentPreview)=>void;onManage:()=>void;
}) {
  const [catalog,setCatalog]=useState<AgentCatalog|null>(null);
  const [isOpen,setIsOpen]=useState(false),[isLoading,setIsLoading]=useState(false);
  const [error,setError]=useState<string|null>(null);
  const root=useRef<HTMLDivElement>(null),toggle=useRef<HTMLButtonElement>(null);
  const requestController=useRef<AbortController|null>(null);
  const currentSession=useRef(session);currentSession.current=session;
  useEffect(()=>{
    setCatalog(null);setIsOpen(false);setError(null);setIsLoading(Boolean(session));
    const controller=new AbortController();requestController.current=controller;
    if(session)void session.listAgents(controller.signal).then(result=>{
      if(!controller.signal.aborted)setCatalog(result);
    }).catch(failure=>{if(!controller.signal.aborted)setError(`读取智能体失败：${String(failure)}`);})
      .finally(()=>{if(!controller.signal.aborted)setIsLoading(false);});
    return()=>requestController.current?.abort();
  },[session]);
  useEffect(()=>{
    if(!isOpen)return;
    root.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus();
    function closeOutside(event:PointerEvent){if(!root.current?.contains(event.target as Node))setIsOpen(false);}
    document.addEventListener('pointerdown',closeOutside);
    return()=>document.removeEventListener('pointerdown',closeOutside);
  },[isOpen]);
  async function readAgents(shouldCreateDefault:boolean){
    if(!session||disabled||isLoading)return;
    const selectedSession=session,controller=new AbortController();requestController.current=controller;setIsLoading(true);setError(null);
    try{
      const result=await session.listAgents(controller.signal);
      if(controller.signal.aborted||currentSession.current!==selectedSession)return;
      setCatalog(result);
      const defaultAgent=result.data.find(agent=>agent.id===result.default_agent_id&&agent.is_enabled);
      if(result.default_agent_id!==null&&!defaultAgent)throw new Error('默认智能体不存在、已停用或已删除，请检查配置');
      if(shouldCreateDefault&&defaultAgent){setIsOpen(false);onCreate(defaultAgent);}
      else setIsOpen(true);
    }catch(failure){if(!controller.signal.aborted&&currentSession.current===selectedSession){setError(`读取智能体失败：${String(failure)}`);setIsOpen(true);}}
    finally{if(!controller.signal.aborted&&currentSession.current===selectedSession)setIsLoading(false);}
  }
  const available=catalog?.data.filter(agent=>agent.is_enabled)??[];
  return <div ref={root} {...stylex.props(styles.root)} onBlur={event=>{if(!event.currentTarget.contains(event.relatedTarget as Node))setIsOpen(false);}} onKeyDown={event=>{
    if(event.key==='Escape'){event.stopPropagation();setIsOpen(false);toggle.current?.focus();}
    if(isOpen&&['ArrowDown','ArrowUp','Home','End'].includes(event.key)){
      event.preventDefault();const choices=Array.from(root.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')??[]),current=choices.indexOf(document.activeElement as HTMLButtonElement);
      const next=event.key==='Home'?0:event.key==='End'?choices.length-1:(current+(event.key==='ArrowUp'?-1:1)+choices.length)%choices.length;
      choices[next]?.focus();
    }
  }}>
    <div {...stylex.props(styles.buttons)}><Button variant="outline" size="sm" disabled={disabled||isLoading||!session} onClick={()=>void readAgents(true)}><Plus/>{isLoading?'读取中…':catalog&&!available.length?'暂无可用智能体':catalog?.default_agent_id===null?'选择智能体':'新建'}</Button><Button ref={toggle} variant="outline" size="icon-sm" aria-label="选择智能体开聊" aria-haspopup="menu" aria-expanded={isOpen} disabled={disabled||isLoading||!session} onClick={()=>isOpen?setIsOpen(false):void readAgents(false)}><CaretDown/></Button></div>
    {error&&!isOpen&&<p role="alert" {...stylex.props(styles.feedback)}>{error}</p>}
    {isOpen&&<div role="menu" aria-label="选择新会话智能体" {...stylex.props(styles.menu)}>
      {error&&<div {...stylex.props(styles.feedback)}><p role="alert">{error}</p><Button variant="ghost" onClick={()=>void readAgents(false)}>重试读取智能体</Button></div>}
      {available.map(agent=><Button key={agent.id} role="menuitem" variant="ghost" xstyle={styles.choice} onClick={()=>{setIsOpen(false);onCreate(agent);}}><span aria-hidden="true">{agent.icon||'🤖'}</span><span {...stylex.props(styles.details)}><strong>{agent.name}</strong>{agent.description&&<span {...stylex.props(styles.description)}>{agent.description}</span>}{agent.id===catalog?.default_agent_id&&<span {...stylex.props(styles.defaultTag)}>默认</span>}</span></Button>)}
      {!error&&catalog&&!available.length&&<p {...stylex.props(styles.feedback)}>暂无可用智能体</p>}
      <Button role="menuitem" variant="ghost" xstyle={styles.choice} onClick={()=>{setIsOpen(false);onManage();}}>管理智能体</Button>
    </div>}
  </div>;
}
