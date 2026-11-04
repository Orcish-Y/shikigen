import assert from 'node:assert/strict';
import test, {afterEach} from 'node:test';
import {JSDOM} from 'jsdom';

const browser = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/'});
for (const name of ['window','document','navigator','Window','HTMLElement','Element','Node','Text','MutationObserver','Event','KeyboardEvent','MouseEvent']) {
  Object.defineProperty(globalThis, name, {configurable:true, value:name === 'window' ? browser.window : browser.window[name]});
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const React = await import('react');
const {render,cleanup,screen,fireEvent,within} = await import('@testing-library/react');
const {AgentsWorkspace} = await import('../src/components/agents/AgentsWorkspace.tsx');
afterEach(cleanup);

test('历史归属显示已删除状态并保留稳定 ID', async () => {
  const {ConversationAgentBadge} = await import('../src/components/agents/ConversationAgentBadge.tsx');
  const {ConversationIdentity} = await import('../src/components/ConversationIdentity.tsx');
  const agent = {id:'deleted-agent',name:'旧助手',icon:'🤖',is_deleted:true};
  const view = render(React.createElement(ConversationAgentBadge,{agent}));
  assert.ok(screen.getByText('旧助手（已删除）'));
  assert.match(screen.getByLabelText('所属智能体：旧助手').title, /deleted-agent/);
  view.unmount();
  render(React.createElement(ConversationIdentity,{session:{id:'thread',title:'历史',agent}}));
  assert.ok(screen.getByText(/旧助手（已删除）/));
  assert.ok(screen.getByText('deleted-agent'));
});

const assistant = {id:'builtin-assistant',name:'内置助手',icon:'🤖',description:'日常聊天与任务',system_prompt:'## 工作方式\n\n保留 **历史**。',model_name:'fixture-model',model_provider:'openai',is_builtin:true,is_enabled:true,is_deleted:false,delegation_enabled:true,tools:[{catalog:'runtime',id:'add',name:'add',kind:'native',tags:['计算'],unavailable_reason:null}],approval_tools:['bash','write_file'],goal_max_continuations:5};

test('进入选中默认，浏览已保存配置，按名称说明搜索和启停筛选，点击只切换预览', async () => {
  const requests=[];
  const session={listAgents:async()=>{requests.push('list');return {data:[{...assistant,id:'other',name:'审阅助手',description:'检查代码',is_builtin:false,is_enabled:false,system_prompt:'',delegation_enabled:false},assistant],default_agent_id:assistant.id};}};
  render(React.createElement(AgentsWorkspace,{session}));
  const preview=await screen.findByRole('region',{name:'智能体预览'});
  assert.ok(await within(preview).findByRole('heading',{name:'内置助手',level:1}));
  const list=screen.getByRole('list',{name:'已保存智能体'});
  assert.match(within(list).getAllByRole('button')[0].textContent,/内置助手/);
  assert.ok(within(preview).getByRole('heading',{name:'工作方式'}));
  assert.ok(within(preview).getByText('fixture-model'));
  assert.ok(within(preview).getByText('最多 5 次'));
  const classification=within(preview).getByLabelText('add 的分类');
  assert.ok(within(classification).getByText('运行时目录'));
  assert.ok(within(classification).getByText('本地函数'));
  assert.ok(within(classification).getByText('计算'));
  assert.equal(screen.queryByText(/工作目录/),null);
  fireEvent.change(screen.getByRole('searchbox',{name:'搜索智能体'}),{target:{value:'检查代码'}});
  assert.equal(within(list).getAllByRole('button').length,1);
  fireEvent.click(within(list).getByRole('button',{name:/审阅助手/}));
  assert.ok(within(preview).getByRole('heading',{name:'审阅助手',level:1}));
  assert.ok(within(preview).getByText('未设置系统指令'));
  assert.equal(screen.queryByRole('textbox'),null);
  assert.equal(screen.queryByRole('button',{name:/删除|测试|保存/}),null);
  fireEvent.change(screen.getByLabelText('启用状态'),{target:{value:'enabled'}});
  assert.ok(screen.getByText('没有匹配的智能体。'));
  fireEvent.change(screen.getByRole('searchbox'),{target:{value:''}});
  assert.equal(within(list).getAllByRole('button').length,1);
  assert.deepEqual(requests,['list']);
});

test('工具目录、执行类型与业务标签分别显示，失效引用仍可查看', async()=> {
  const tools=[
    {catalog:'tool_library',id:'http-id',name:'search_api',kind:'http',tags:['搜索','mcp'],unavailable_reason:'工具已停用'},
    {catalog:'runtime',id:'remote-id',name:'remote_search',kind:'mcp',tags:[],unavailable_reason:null},
    {catalog:'tool_library',id:'deleted-id',name:'old_tool',kind:null,tags:[],unavailable_reason:'工具已删除'},
  ];
  render(React.createElement(AgentsWorkspace,{session:{listAgents:async()=>({data:[{...assistant,tools}],default_agent_id:assistant.id})}}));
  const preview=await screen.findByRole('region',{name:'智能体预览'});
  const classification=await within(preview).findByLabelText('search_api 的分类');
  assert.ok(within(classification).getByText('工具库'));
  assert.ok(within(classification).getByText('HTTP'));
  assert.ok(within(classification).getByText('mcp'));
  assert.ok(within(preview).getByText('工具已停用'));
  assert.ok(within(preview).getByText('工具已删除'));
  assert.ok(within(within(preview).getByLabelText('remote_search 的分类')).getByText('MCP'));
  assert.ok(within(preview).getByText('old_tool'));
});

test('读取中、失败重试、空列表和无默认分别反馈；过期响应不覆盖新连接', async () => {
  let resolveOld;
  const oldSession={listAgents:()=>new Promise(resolve=>{resolveOld=resolve;})};
  const view=render(React.createElement(AgentsWorkspace,{session:oldSession}));
  assert.ok(screen.getByText('正在读取智能体…'));
  let attempts=0;
  const session={listAgents:async()=>{if(attempts++===0)throw new Error('暂不可读');return {data:[],default_agent_id:null};}};
  view.rerender(React.createElement(AgentsWorkspace,{session}));
  assert.match((await screen.findByRole('alert')).textContent,/暂不可读/);
  fireEvent.click(screen.getByRole('button',{name:'重试读取智能体'}));
  assert.ok(await screen.findByText('暂无智能体。'));
  assert.ok(screen.getByText('未指定默认智能体，请从列表选择。'));
  await React.act(async()=>resolveOld({data:[assistant],default_agent_id:assistant.id}));
  assert.equal(screen.queryByRole('heading',{name:'内置助手'}),null);
  view.rerender(React.createElement(AgentsWorkspace,{session:{listAgents:async()=>({data:[assistant],default_agent_id:null})}}));
  const entry=await screen.findByRole('button',{name:/内置助手/});
  assert.equal(screen.queryByRole('heading',{name:'内置助手',level:1}),null);
  fireEvent.click(entry);
  assert.ok(await screen.findByRole('heading',{name:'内置助手',level:1}));
});
