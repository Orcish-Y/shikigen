import test,{afterEach} from 'node:test';
import assert from 'node:assert/strict';
import {JSDOM} from 'jsdom';
const browser=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const name of ['window','document','navigator','Window','HTMLElement','Element','Node','Text','MutationObserver','Event','KeyboardEvent','MouseEvent'])Object.defineProperty(globalThis,name,{configurable:true,value:name==='window'?browser.window:browser.window[name]});
globalThis.IS_REACT_ACT_ENVIRONMENT=true;
browser.window.HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','');};
browser.window.HTMLDialogElement.prototype.close=function(){this.removeAttribute('open');};
const React=await import('react');
const {render,cleanup,screen,fireEvent,within,waitFor}=await import('@testing-library/react');
const {AgentsWorkspace}=await import('../src/components/agents/AgentsWorkspace.tsx');
afterEach(cleanup);

const add={catalog:'runtime',id:'add',name:'add',display_name:'加法',kind:'native',tags:['计算'],unavailable_reason:null};
const remote={catalog:'tool_library',id:'stable-id',name:'query_current',display_name:'资料查询',kind:'http',tags:['搜索'],unavailable_reason:null};
const missingToolPreview={catalog:'tool_library',id:'deleted-id',name:'old_query',kind:null,tags:[],unavailable_reason:'工具已删除'};
const assistant={id:'builtin-assistant',name:'内置助手',icon:'🤖',description:'',system_prompt:null,model_name:'fixture',model_provider:'openai',is_builtin:true,is_enabled:true,is_deleted:false,delegation_enabled:false,auto_compaction_enabled:true,tools:[add,missingToolPreview],approval_tools:['write_file','bash']};

test('选择工具只改变草稿，保留失效原因，可移除并保存稳定引用',async()=>{
  let configuration={...assistant,model_name:null};
  const writes=[];
  const session={
    listAgents:async()=>({data:[assistant],default_agent_id:assistant.id,version:'v1'}),
    getAgent:async()=>({configuration,version:'v1',global_model_name:'fixture',default_agent_id:assistant.id,data:assistant}),
    listTools:async()=>({data:[add,remote],unavailable_reason:null}),
    saveAgent:async(id,draft,version)=>{writes.push({id,draft,version});configuration={...configuration,...draft};return {configuration,version:'v2',global_model_name:'fixture',default_agent_id:assistant.id};},
  };
  render(React.createElement(AgentsWorkspace,{session}));
  fireEvent.click(await screen.findByRole('button',{name:'编辑智能体'}));
  const tools=await screen.findByRole('region',{name:'已选工具'});
  assert.ok(within(tools).getByText('工具已删除'));
  fireEvent.click(within(tools).getByRole('button',{name:'选择工具'}));
  const picker=await screen.findByRole('dialog',{name:'选择工具'});
  fireEvent.change(within(picker).getByRole('searchbox',{name:'搜索工具'}),{target:{value:'资料'}});
  fireEvent.click(await within(picker).findByRole('checkbox',{name:/资料查询/}));
  assert.equal(writes.length,0);
  fireEvent.click(within(picker).getByRole('button',{name:'完成选择'}));
  fireEvent.click(within(tools).getByRole('button',{name:'移除 old_query'}));
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  await waitFor(()=>assert.equal(writes.length,1));
  assert.deepEqual(writes[0].draft.tools,[
    {catalog:'runtime',id:'add',name:'add'},
    {catalog:'tool_library',id:'stable-id',name:'query_current'},
  ]);
  assert.equal(writes[0].version,'v1');
  assert.ok(within(tools).getByText('普通工具 · 2'));
});

test('移除全部工具可保存，失效引用也可直接保存',async()=>{
  let configuration={...assistant,model_name:null};
  const writes=[];
  const session={listAgents:async()=>({data:[assistant],default_agent_id:assistant.id,version:'v1'}),
    getAgent:async()=>({configuration,version:'v1',global_model_name:'fixture',default_agent_id:assistant.id,data:assistant}),
    listTools:async()=>({data:[add],unavailable_reason:null}),
    saveAgent:async(id,draft)=>{writes.push(draft);configuration={...configuration,...draft};return {configuration,version:'v2',global_model_name:'fixture',default_agent_id:assistant.id};}};
  render(React.createElement(AgentsWorkspace,{session}));
  fireEvent.click(await screen.findByRole('button',{name:'编辑智能体'}));
  await screen.findByRole('region',{name:'已选工具'});
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  await waitFor(()=>assert.equal(writes.length,1));
  assert.equal(writes[0].tools[1].id,'deleted-id');
  await screen.findByText('智能体已保存。');
  fireEvent.click(screen.getByRole('button',{name:'移除 add'}));
  fireEvent.click(screen.getByRole('button',{name:'移除 old_query'}));
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  await waitFor(()=>assert.equal(writes.length,2));
  assert.deepEqual(writes[1].tools,[]);
  assert.ok(screen.getByText('未选择普通工具'));
});

test('来源失效不能新增选择，目录失败可重试且不丢失已选项',async()=>{
  const disabledToolPreview={...remote,unavailable_reason:'工具已停用'};
  const mcp={...remote,id:'mcp-id',name:'remote_query',display_name:'远程查询',kind:'mcp',connection_id:'connection-7',remote_name:'query',unavailable_reason:'MCP connection does not exist'};
  let attempts=0;
  const session={listAgents:async()=>({data:[assistant],default_agent_id:assistant.id,version:'v1'}),
    getAgent:async()=>({configuration:{...assistant,model_name:null},version:'v1',global_model_name:'fixture',default_agent_id:assistant.id,data:assistant}),
    saveAgent:async()=>{throw new Error('未请求保存');},
    listTools:async()=>{if(attempts++<2)throw new Error('临时读取失败');return {data:[add,disabledToolPreview,mcp],unavailable_reason:null};}};
  render(React.createElement(AgentsWorkspace,{session}));
  fireEvent.click(await screen.findByRole('button',{name:'编辑智能体'}));
  await screen.findByRole('region',{name:'已选工具'});
  fireEvent.click(screen.getByRole('button',{name:'选择工具'}));
  const picker=await screen.findByRole('dialog',{name:'选择工具'});
  await within(picker).findByText(/读取工具目录失败/);
  fireEvent.click(within(picker).getByRole('button',{name:'刷新工具目录'}));
  assert.equal((await within(picker).findByRole('checkbox',{name:/资料查询/})).disabled,true);
  assert.equal(within(picker).getByRole('checkbox',{name:/远程查询/}).disabled,true);
  assert.ok(within(picker).getByText('MCP 来源：connection-7 / query'));
  assert.equal(within(picker).getByRole('checkbox',{name:/加法/}).checked,true);
  assert.equal(within(picker).getByRole('checkbox',{name:/old_query/}).checked,true);
});
