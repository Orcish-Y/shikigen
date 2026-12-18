import React from 'react';
import {createRoot} from 'react-dom/client';
import * as stylex from '@stylexjs/stylex';
import '../../src/styles.css';
import {AgentEditor} from '../../src/components/agents/AgentEditor';

// Real editor and drawer, deterministic configuration transport for layout only.
const configuration={id:'layout-agent',name:'多轮草稿助手',icon:'🤖',description:'验证抽屉覆盖和临时测试输入',system_prompt:'请用简洁的中文回答。',model_name:null,is_enabled:true,is_builtin:false,is_deleted:false,tools:[],delegation_enabled:false,auto_compaction_enabled:true};
const initial={configuration,version:'layout',global_model_name:'fixture-model',default_agent_id:null};
const preview={...configuration,model_name:'fixture-model',model_provider:'openai',approval_tools:[]};
const session={getAgent:async()=>initial,saveAgent:async()=>initial,listAgents:async()=>({data:[preview],version:'layout',default_agent_id:null})};
const styles=stylex.create({shell:{display:'flex',height:'100dvh',width:'100%',overflow:'hidden'}});
createRoot(document.getElementById('root')!).render(<div {...stylex.props(styles.shell)}><AgentEditor session={session} initial={initial} preview={preview} defaultAgentId={null} onCatalogChanged={()=>{}} onSaved={async()=>{}} onExit={()=>{}}/></div>);
