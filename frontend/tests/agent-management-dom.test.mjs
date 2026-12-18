import assert from 'node:assert/strict';
import test, {afterEach} from 'node:test';
import {JSDOM} from 'jsdom';

const browser = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/'});
for (const name of ['window','document','navigator','Window','HTMLElement','Element','Node','Text','MutationObserver','Event','KeyboardEvent','MouseEvent']) {
  Object.defineProperty(globalThis, name, {configurable:true, value:name === 'window' ? browser.window : browser.window[name]});
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const React = await import('react');
const {render,cleanup,screen,fireEvent,within,waitFor,act} = await import('@testing-library/react');
const {AgentsWorkspace} = await import('../src/components/agents/AgentsWorkspace.tsx');
const {NewConversationButton} = await import('../src/components/agents/NewConversationButton.tsx');
const {BackendRequestError} = await import('../src/backend-client.ts');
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

const assistant = {id:'builtin-assistant',name:'内置助手',icon:'🤖',description:'日常聊天与任务',system_prompt:'## 工作方式\n\n保留 **历史**。',model_name:'fixture-model',model_provider:'openai',is_builtin:true,is_enabled:true,is_deleted:false,delegation_enabled:true,auto_compaction_enabled:true,tools:[{catalog:'runtime',id:'add',name:'add',kind:'native',tags:['计算'],unavailable_reason:null}],approval_tools:['bash','write_file']};

test('自建智能体确认后删除，预览回到默认项并通知历史会话', async()=>{
  const other={...assistant,id:'other',name:'备用助手',is_builtin:false};
  let catalog={data:[assistant,other],default_agent_id:assistant.id,version:'v1'};
  const deletions=[], confirmedAgentIds=[];
  let finishDeletion;
  const session={listAgents:async()=>catalog,deleteAgent:async(id,version)=>{
    deletions.push([id,version]);
    await new Promise(resolve=>{finishDeletion=resolve;});
    catalog={...catalog,data:[assistant],version:'v2'};
  }};
  render(React.createElement(React.Fragment,null,
    React.createElement(AgentsWorkspace,{session,onAgentDeletionObserved:(agentId,isDeleted)=>{if(isDeleted)confirmedAgentIds.push(agentId);}}),
    React.createElement(NewConversationButton,{session,disabled:false,onCreate:()=>{},onManage:()=>{}}),
  ));
  await screen.findByRole('heading',{name:'内置助手',level:1});
  const conversationPicker=screen.getByRole('button',{name:'选择智能体开聊'});
  fireEvent.click(conversationPicker);
  await screen.findByRole('menuitem',{name:/备用助手/});
  fireEvent.click(conversationPicker);
  assert.equal(screen.queryByRole('button',{name:'删除智能体'}),null);
  fireEvent.click(screen.getByRole('button',{name:/^备用助手/}));
  fireEvent.click(screen.getByRole('button',{name:'删除智能体'}));
  const dialog=await screen.findByRole('dialog');
  assert.match(dialog.textContent,/备用助手.*历史会话.*等待审批/);
  fireEvent.click(within(dialog).getByRole('button',{name:'取消'}));
  assert.deepEqual(deletions,[]);
  fireEvent.click(screen.getByRole('button',{name:'删除智能体'}));
  fireEvent.click(screen.getByRole('button',{name:'确认删除'}));
  assert.deepEqual(deletions,[['other','v1']]);
  assert.deepEqual(confirmedAgentIds,[]);
  await act(async()=>finishDeletion());
  await screen.findByText('智能体已删除。');
  assert.deepEqual(confirmedAgentIds,['other']);
  assert.ok(screen.getByRole('heading',{name:'内置助手',level:1}));
  assert.equal(screen.queryByRole('button',{name:/^备用助手/}),null);
  fireEvent.click(conversationPicker);
  await screen.findByRole('menuitem',{name:/内置助手/});
  assert.equal(screen.queryByRole('menuitem',{name:/备用助手/}),null);
});

test('默认自建项保护、运行中拒绝与删除结果不明均可核实',async()=>{
  const other={...assistant,id:'other',name:'备用助手',is_builtin:false};
  let catalog={data:[assistant,other],default_agent_id:other.id,version:'v1'};
  let requests=0;
  const observedDeletions=[];
  const pendingAgentDeletions=new Set();
  const session={listAgents:async()=>catalog,deleteAgent:async()=>{
    requests++;
    if(requests===1)throw new BackendRequestError(409,'智能体有运行中的任务',null);
    throw new Error('删除响应丢失');
  }};
  const managementPage=React.createElement(AgentsWorkspace,{session,pendingAgentDeletions,onAgentDeletionObserved:(agentId,isDeleted)=>observedDeletions.push({agentId,isDeleted})});
  const workspace=render(managementPage);
  await screen.findByRole('heading',{name:'备用助手',level:1});
  assert.equal(screen.getByRole('button',{name:'删除智能体'}).disabled,true);
  assert.ok(screen.getByText(/先切换默认智能体/));
  catalog={...catalog,default_agent_id:assistant.id,version:'v2'};
  fireEvent.click(screen.getByRole('button',{name:'刷新'}));
  await screen.findByRole('heading',{name:'内置助手',level:1});
  fireEvent.click(screen.getByRole('button',{name:/^备用助手/}));
  fireEvent.click(screen.getByRole('button',{name:'删除智能体'}));
  fireEvent.click(screen.getByRole('button',{name:'确认删除'}));
  assert.match((await screen.findByRole('alert')).textContent,/运行中的任务/);
  assert.deepEqual(observedDeletions,[]);
  fireEvent.click(screen.getByRole('button',{name:'读取最新状态'}));
  await screen.findByText('已读取最新保存状态，请核对后再操作。');
  assert.deepEqual(observedDeletions,[{agentId:'other',isDeleted:false}]);
  fireEvent.click(screen.getByRole('button',{name:'删除智能体'}));
  fireEvent.click(screen.getByRole('button',{name:'确认删除'}));
  assert.match((await screen.findByRole('alert')).textContent,/结果待核实/);
  assert.equal(screen.getByRole('button',{name:'删除智能体'}).disabled,true);
  fireEvent.click(screen.getByRole('button',{name:'核实操作结果'}));
  await screen.findByText('已读取最新保存状态，请核对后再操作。');
  assert.deepEqual(observedDeletions.slice(1),[{agentId:'other',isDeleted:false}]);
  assert.ok(screen.getByRole('heading',{name:'备用助手',level:1}));
  workspace.unmount();
  catalog={...catalog,data:[assistant],version:'v3'};
  render(managementPage);
  await screen.findByRole('heading',{name:'内置助手',level:1});
  assert.deepEqual(observedDeletions.at(-1),{agentId:'other',isDeleted:true});
  assert.equal(requests,2);
});

function previewAgentConfiguration(configuration) {
  return {...assistant,...configuration,model_name:configuration.model_name??'fixture-model',tools:configuration.tools.map(reference=>({kind:null,tags:[],unavailable_reason:'工具已删除',...assistant.tools.find(tool=>tool.catalog===reference.catalog&&tool.id===reference.id),...reference}))};
}

test('委派开关先修改草稿，保存后预览显示新状态',async()=>{
  let configuration={...assistant,model_name:null};
  const writes=[];
  const session={
    listAgents:async()=>({data:[previewAgentConfiguration(configuration)],default_agent_id:assistant.id,version:'v1'}),
    getAgent:async()=>({configuration,version:'v1',global_model_name:'fixture-model',default_agent_id:assistant.id,data:previewAgentConfiguration(configuration)}),
    saveAgent:async(id,draft)=>{writes.push(draft);configuration={...configuration,...draft};return {configuration,version:'v2',global_model_name:'fixture-model',default_agent_id:assistant.id};},
  };
  render(React.createElement(AgentsWorkspace,{session}));
  await screen.findByRole('heading',{name:'内置助手',level:1});
  fireEvent.click(screen.getByRole('button',{name:'编辑智能体'}));
  const toggle=await screen.findByRole('switch',{name:'允许固定子智能体委派'});
  assert.equal(toggle.checked,true);
  fireEvent.click(toggle);
  assert.equal(writes.length,0);
  assert.equal(configuration.delegation_enabled,true);
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  await screen.findByText('智能体已保存。');
  assert.equal(writes[0].delegation_enabled,false);
  fireEvent.click(screen.getByRole('button',{name:'返回预览'}));
  const delegation=await screen.findByRole('region',{name:'固定子智能体委派'});
  assert.match(delegation.textContent,/未开启/);
});

test('默认切换保留当前预览，默认项禁止停用，编辑启停保存后生效',async()=>{
  const other={...assistant,id:'other',name:'备用助手',is_builtin:false};
  let catalog={data:[assistant,other],default_agent_id:assistant.id,version:'v1'};
  let finishDefault;
  const writes=[],catalogReads=[];
  const session={
    listAgents:async()=>{catalogReads.push(catalog.version);return catalog;},
    getAgent:async id=>({configuration:{...catalog.data.find(agent=>agent.id===id),model_name:null},version:catalog.version,global_model_name:'fixture-model',default_agent_id:catalog.default_agent_id,data:catalog.data.find(agent=>agent.id===id)}),
    setDefaultAgent:async(id,version)=>{writes.push(['default',id,version]);await new Promise(resolve=>{finishDefault=resolve;});catalog={...catalog,default_agent_id:id,version:'v2'};},
    setAgentEnabled:async()=>{throw new Error('编辑开关不应立即提交');},
    saveAgent:async(id,draft,version)=>{writes.push(['save',id,draft,version]);catalog={...catalog,version:'v3',data:catalog.data.map(agent=>agent.id===id?previewAgentConfiguration({...agent,...draft}):agent)};return {configuration:{...catalog.data.find(agent=>agent.id===id),model_name:null},version:'v3',global_model_name:'fixture-model',default_agent_id:catalog.default_agent_id};},
  };
  render(React.createElement(AgentsWorkspace,{session}));
  await screen.findByRole('heading',{name:'内置助手',level:1});
  assert.equal(screen.getByRole('button',{name:'停用智能体'}).disabled,true);
  fireEvent.click(within(screen.getByRole('list',{name:'已保存智能体'})).getByRole('button',{name:/^备用助手/}));
  fireEvent.click(screen.getByRole('button',{name:'设为默认智能体'}));
  await waitFor(()=>assert.equal(writes.length,1));
  assert.deepEqual(catalogReads,['v1']);
  assert.equal(screen.getByRole('button',{name:'刷新'}).disabled,true);
  assert.equal(screen.getByRole('button',{name:'编辑智能体'}).disabled,true);
  await act(async()=>finishDefault());
  assert.deepEqual(catalogReads,['v1','v2']);
  assert.ok(screen.getByRole('heading',{name:'备用助手',level:1}));
  assert.match(within(screen.getByRole('list',{name:'已保存智能体'})).getAllByRole('button')[0].textContent,/备用助手/);
  fireEvent.click(within(screen.getByRole('list',{name:'已保存智能体'})).getByRole('button',{name:/^内置助手/}));
  fireEvent.click(screen.getByRole('button',{name:'编辑智能体'}));
  const toggle=await screen.findByRole('switch',{name:'启用智能体'});
  fireEvent.click(toggle);
  assert.equal(writes.length,1);
  assert.equal(screen.getByRole('button',{name:'设为默认智能体'}).disabled,true);
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  await waitFor(()=>assert.equal(writes.length,2));
  assert.equal(writes[1][2].is_enabled,false);
  assert.equal(writes[1][3],'v2');
});

test('启停成功后列表刷新失败，只重试查询',async()=>{
  const other={...assistant,id:'other',name:'备用助手',is_builtin:false};
  let catalog={data:[assistant,other],default_agent_id:assistant.id,version:'v1'};
  let writes=0;
  let shouldFailRefresh=false;
  const session={
    listAgents:async()=>{
      if(shouldFailRefresh)throw new Error('暂时无法读取');
      return catalog;
    },
    setAgentEnabled:async()=>{
      writes++;
      catalog={...catalog,version:'v2',data:[assistant,{...other,is_enabled:false}]};
      shouldFailRefresh=true;
    },
  };
  render(React.createElement(AgentsWorkspace,{session}));
  await screen.findByRole('heading',{name:'内置助手',level:1});
  fireEvent.click(screen.getByRole('button',{name:'停用备用助手'}));
  assert.match((await screen.findByRole('alert')).textContent,/刷新智能体状态失败/);
  assert.ok(screen.getByText('智能体已停用。'));
  assert.equal(screen.getByRole('button',{name:'停用备用助手'}).disabled,true);
  shouldFailRefresh=false;
  fireEvent.click(screen.getByRole('button',{name:'读取最新状态'}));
  await screen.findByText('已读取最新保存状态，请核对后再操作。');
  assert.equal(screen.getByRole('button',{name:'启用备用助手'}).disabled,false);
  assert.equal(writes,1);
});

for(const isUnknown of [false,true])test(`启停${isUnknown?'响应丢失':'明确拒绝'}保留原事实，读取核实不重发`,async()=>{
  const other={...assistant,id:'other',name:'备用助手',is_builtin:false};
  let catalog={data:[assistant,other],default_agent_id:assistant.id,version:'v1'},writes=0;
  const session={listAgents:async()=>catalog,setAgentEnabled:async()=>{
    writes++;
    if(isUnknown){catalog={...catalog,version:'v2',data:[assistant,{...other,is_enabled:false}]};throw new Error('响应丢失');}
    throw new BackendRequestError(409,'配置已变化',null);
  }};
  render(React.createElement(AgentsWorkspace,{session}));
  await screen.findByRole('heading',{name:'内置助手',level:1});
  fireEvent.click(screen.getByRole('button',{name:'停用备用助手'}));
  await screen.findByRole('alert');
  assert.equal(screen.getByRole('button',{name:'停用备用助手'}).disabled,isUnknown);
  fireEvent.click(screen.getByRole('button',{name:isUnknown?'核实操作结果':'读取最新状态'}));
  await screen.findByText('已读取最新保存状态，请核对后再操作。');
  assert.ok(screen.getByRole('button',{name:isUnknown?'启用备用助手':'停用备用助手'}));
  assert.equal(writes,1);
});

test('编辑未保存修改时默认操作要求先保存，独立设默认不写配置',async()=>{
  const other={...assistant,id:'other',name:'备用助手',is_builtin:false};
  let catalog={data:[assistant,other],default_agent_id:assistant.id,version:'v1'},saves=0,defaults=0;
  const session={
    listAgents:async()=>catalog,
    getAgent:async id=>({configuration:{...catalog.data.find(agent=>agent.id===id),model_name:null},version:catalog.version,default_agent_id:catalog.default_agent_id,global_model_name:'fixture-model',data:other}),
    saveAgent:async(id,draft)=>{saves++;catalog={...catalog,version:'v2',data:[assistant,previewAgentConfiguration({...other,...draft})]};return {configuration:{...other,...draft},version:'v2',default_agent_id:assistant.id,global_model_name:'fixture-model'};},
    setDefaultAgent:async id=>{defaults++;catalog={...catalog,version:'v3',default_agent_id:id};},
  };
  render(React.createElement(AgentsWorkspace,{session}));
  await screen.findByRole('heading',{name:'内置助手',level:1});
  fireEvent.click(within(screen.getByRole('list',{name:'已保存智能体'})).getByRole('button',{name:/备用助手/}));
  fireEvent.click(screen.getByRole('button',{name:'编辑智能体'}));
  const name=await screen.findByRole('textbox',{name:'名称'});
  fireEvent.change(name,{target:{value:'新名称'}});
  assert.equal(screen.getByRole('button',{name:'设为默认智能体'}).disabled,true);
  assert.ok(screen.getByText('有未保存修改，请先保存'));
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  await screen.findByText('智能体已保存。');
  fireEvent.click(screen.getByRole('button',{name:'设为默认智能体'}));
  await screen.findByText('已设置默认智能体。');
  assert.equal(saves,1);assert.equal(defaults,1);
  assert.equal(screen.getByRole('switch',{name:'启用智能体'}).disabled,true);
});

for(const hasLocalChanges of [false,true])test(`默认冲突核实${hasLocalChanges?'保留脏草稿且不推进保存版本':'刷新干净草稿'}，不能覆盖他人配置`,async()=>{
  const other={...assistant,id:'other',name:'备用助手',is_builtin:false};
  let configuration={...other,model_name:null},version='v1';
  const catalog=()=>({data:[assistant,previewAgentConfiguration({...other,...configuration})],default_agent_id:assistant.id,version});
  const session={
    listAgents:async()=>catalog(),
    getAgent:async()=>({configuration,version,default_agent_id:assistant.id,global_model_name:'fixture-model',data:other}),
    setDefaultAgent:async()=>{configuration={...configuration,description:'其他客户端的新说明'};version='v2';throw new BackendRequestError(409,'配置已变化',null);},
    saveAgent:async(id,draft,expectedVersion)=>{if(expectedVersion!==version)throw new BackendRequestError(409,'配置已变化，草稿未提交',null);configuration={...configuration,...draft};return {configuration,version,default_agent_id:assistant.id,global_model_name:'fixture-model'};},
  };
  render(React.createElement(AgentsWorkspace,{session}));
  await screen.findByRole('heading',{name:'内置助手',level:1});
  fireEvent.click(within(screen.getByRole('list',{name:'已保存智能体'})).getByRole('button',{name:/备用助手/}));
  fireEvent.click(screen.getByRole('button',{name:'编辑智能体'}));
  await screen.findByRole('textbox',{name:'名称'});
  fireEvent.click(screen.getByRole('button',{name:'设为默认智能体'}));
  await screen.findByRole('alert');
  if(hasLocalChanges)fireEvent.change(screen.getByRole('textbox',{name:'名称'}),{target:{value:'本地草稿'}});
  fireEvent.click(screen.getByRole('button',{name:'读取最新状态'}));
  await screen.findByText('已读取最新保存状态，请核对后再操作。');
  if(hasLocalChanges){
    assert.equal(screen.getByRole('textbox',{name:'名称'}).value,'本地草稿');
    fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
    await screen.findByText(/保存失败.*配置已变化/);
    assert.equal(configuration.description,'其他客户端的新说明');
  }else assert.equal(screen.getByRole('textbox',{name:'说明'}).value,'其他客户端的新说明');
});

test('自动压缩可以单独关闭，保存后重新打开编辑器仍为关闭',async()=>{
  let configuration={...assistant};
  const session={
    listAgents:async()=>({data:[previewAgentConfiguration(configuration)],default_agent_id:assistant.id,version:'v1'}),
    getAgent:async()=>({configuration,version:'v1',global_model_name:'fixture-model'}),
    saveAgent:async(_id,draft)=>{
      configuration={...configuration,...draft};
      return {configuration,version:'v2',global_model_name:'fixture-model'};
    },
  };
  render(React.createElement(AgentsWorkspace,{session}));
  fireEvent.click(await screen.findByRole('button',{name:'编辑智能体'}));
  const toggle=await screen.findByRole('switch',{name:'自动压缩上下文'});
  assert.equal(toggle.checked,true);
  fireEvent.click(toggle);
  assert.equal(configuration.auto_compaction_enabled,true);
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  await screen.findByText('智能体已保存。');
  assert.equal(configuration.auto_compaction_enabled,false);
  fireEvent.click(screen.getByRole('button',{name:'返回预览'}));
  fireEvent.click(await screen.findByRole('button',{name:'编辑智能体'}));
  assert.equal((await screen.findByRole('switch',{name:'自动压缩上下文'})).checked,false);
});

test('新建只创建草稿，取消恢复选择；复制保存后取得自建身份且默认不变', async()=>{
  let savedConfiguration={...assistant,model_name:null,auto_compaction_enabled:false};
  const catalog={data:[assistant],default_agent_id:assistant.id}, writes=[],reads=[];
  const session={
    listAgents:async()=>catalog,
    getAgent:async id=>{reads.push(id);return {configuration:savedConfiguration,version:'v1',global_model_name:'fixture-model',data:previewAgentConfiguration(savedConfiguration)};},
    saveAgent:async()=>{throw new Error('新建不应更新来源');},
    createAgent:async request=>{writes.push(request);savedConfiguration={...savedConfiguration,...request.configuration,id:'server-created-agent',is_builtin:false};return {agent_id:savedConfiguration.id};},
  };
  render(React.createElement(AgentsWorkspace,{session}));
  await waitFor(()=>assert.equal(screen.getByRole('button',{name:'新建智能体'}).disabled,false));
  fireEvent.click(screen.getByRole('button',{name:'新建智能体'}));
  assert.equal((await screen.findByRole('textbox',{name:'名称'})).value,'新智能体');
  assert.ok(screen.getByText('未选择普通工具'));
  assert.match(screen.getByText(/general \/ bash/).textContent,/未开启/);
  assert.equal(screen.getByRole('switch',{name:'自动压缩上下文'}).checked,true);
  assert.equal(writes.length,0);
  fireEvent.click(screen.getByRole('button',{name:'取消新建'}));
  fireEvent.click(screen.getByRole('button',{name:'放弃并离开'}));
  assert.ok(await screen.findByRole('heading',{name:'内置助手',level:1}));
  fireEvent.click(screen.getByRole('button',{name:'复制智能体'}));
  assert.equal((await screen.findByRole('textbox',{name:'名称'})).value,'内置助手 副本');
  assert.equal(writes.length,0);
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  await screen.findByText('智能体已保存。');
  assert.equal(screen.getByRole('textbox',{name:'名称'}).value,'内置助手 副本');
  assert.equal(writes.length,1);
  assert.equal(writes[0].source_agent_id,'builtin-assistant');
  assert.equal(writes[0].configuration.auto_compaction_enabled,false);
  assert.deepEqual(writes[0].configuration.tools,[{catalog:'runtime',id:'add',name:'add'}]);
  assert.notEqual(savedConfiguration.id,'builtin-assistant');
  assert.equal(writes[0].id,undefined);
  assert.equal(writes[0].request_id,undefined);
  assert.equal(reads.at(-1),'server-created-agent');
  assert.equal(catalog.default_agent_id,'builtin-assistant');
  assert.ok(screen.getByRole('region',{name:'智能体编辑器'}));
});

for(const failureMode of ['rejected','saved-response-lost','unsaved-response-lost'])test(`新建保存 ${failureMode} 弹窗报错、保留草稿且不跳转`,async()=>{
  const configurations=new Map([[assistant.id,{...assistant,model_name:null}]]),writes=[],reads=[];
  const session={
    listAgents:async()=>({data:[...configurations.values()].map(previewAgentConfiguration),default_agent_id:assistant.id}),
    getAgent:async id=>{reads.push(id);const configuration=configurations.get(id);if(!configuration)throw new BackendRequestError(404,'尚未创建',null);return {configuration,version:'v1',global_model_name:'fixture-model',data:assistant};},
    saveAgent:async()=>{throw new Error('不应修改来源');},
    createAgent:async request=>{
      writes.push(request);
      if(failureMode==='saved-response-lost')configurations.set('server-created-agent',{...assistant,...request.configuration,id:'server-created-agent',is_builtin:false,tools:[],delegation_enabled:false});
      if(failureMode==='rejected')throw new BackendRequestError(409,'配置已变化',null);
      throw new Error('响应丢失');
    },
  };
  render(React.createElement(AgentsWorkspace,{session}));
  await waitFor(()=>assert.equal(screen.getByRole('button',{name:'新建智能体'}).disabled,false));
  fireEvent.click(screen.getByRole('button',{name:'新建智能体'}));
  fireEvent.change(await screen.findByRole('textbox',{name:'名称'}),{target:{value:'保留的新助手'}});
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  const dialog=await screen.findByRole('dialog',{name:'创建智能体失败'});
  assert.match(within(dialog).getByRole('alert').textContent,failureMode==='rejected'?/配置已变化/:/响应丢失/);
  assert.ok(screen.getByRole('region',{name:'智能体编辑器'}));
  assert.equal(screen.queryByRole('region',{name:'智能体预览'}),null);
  fireEvent.click(within(dialog).getByRole('button',{name:'继续编辑'}));
  assert.equal(screen.queryByRole('dialog'),null);
  assert.equal(writes.length,1);
  assert.deepEqual(reads,[assistant.id]);
  assert.equal(screen.getByRole('textbox',{name:'名称'}).value,'保留的新助手');
});

test('创建取得 ID 后保持编辑器，详情失败只重试读取',async()=>{
  let configuration={...assistant,model_name:null};
  const creations=[],reads=[];
  let resolveCreation,rejectFirstDetail;
  let detailAttempts=0;
  const session={
    listAgents:async()=>({data:[assistant],default_agent_id:assistant.id}),
    getAgent:async id=>{
      reads.push(id);
      if(id==='server-generated-id'&&detailAttempts++===0)return new Promise((resolve,reject)=>{rejectFirstDetail=reject;});
      return {configuration,version:'v1',global_model_name:'fixture-model',data:previewAgentConfiguration(configuration)};
    },
    createAgent:request=>{creations.push(request);configuration={...configuration,...request.configuration,id:'server-generated-id',is_builtin:false,tools:[],delegation_enabled:false};return new Promise(resolve=>{resolveCreation=resolve;});},
    saveAgent:async()=>{throw new Error('新建不应发起更新');},
  };
  render(React.createElement(AgentsWorkspace,{session}));
  await waitFor(()=>assert.equal(screen.getByRole('button',{name:'新建智能体'}).disabled,false));
  fireEvent.click(screen.getByRole('button',{name:'新建智能体'}));
  fireEvent.change(await screen.findByRole('textbox',{name:'名称'}),{target:{value:'后端生成的助手'}});
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  assert.ok(screen.getByRole('region',{name:'智能体编辑器'}));
  assert.equal(screen.getByRole('textbox',{name:'名称'}).disabled,true);
  assert.deepEqual(reads,[assistant.id]);
  await act(async()=>resolveCreation({agent_id:'server-generated-id'}));
  assert.ok(screen.getByRole('region',{name:'智能体编辑器'}));
  assert.equal(screen.getByRole('textbox',{name:'名称'}).disabled,true);
  await act(async()=>rejectFirstDetail(new Error('详情暂不可读')));
  assert.match(screen.getByRole('alert').textContent,/创建已成功.*详情暂不可读/);
  assert.equal(screen.getByRole('textbox',{name:'名称'}).value,'后端生成的助手');
  fireEvent.click(screen.getByRole('button',{name:'核实保存结果'}));
  await screen.findByText('智能体已保存。');
  assert.ok(screen.getByRole('region',{name:'智能体编辑器'}));
  assert.equal(creations.length,1);
  assert.equal(creations[0].id,undefined);
  assert.equal(creations[0].request_id,undefined);
  assert.deepEqual(reads,[assistant.id,'server-generated-id','server-generated-id']);
});

test('创建详情读取期间留在原编辑器，成功后只在明确返回时进入预览',async()=>{
  let isCreated=false,resolveDetail;
  let createdConfiguration={...assistant,id:'created-agent',name:'新智能体',is_builtin:false,tools:[],delegation_enabled:false};
  const session={
    listAgents:async()=>({data:isCreated?[assistant,createdConfiguration]:[assistant],default_agent_id:assistant.id}),
    getAgent:async id=>id===createdConfiguration.id?new Promise(resolve=>{resolveDetail=resolve;}):{configuration:{...assistant,model_name:null},data:assistant,version:'v1',global_model_name:'fixture-model'},
    createAgent:async request=>{createdConfiguration={...createdConfiguration,...request.configuration};isCreated=true;return {agent_id:createdConfiguration.id};},
    saveAgent:async()=>{throw new Error('不应更新来源');},
  };
  render(React.createElement(AgentsWorkspace,{session}));
  await waitFor(()=>assert.equal(screen.getByRole('button',{name:'新建智能体'}).disabled,false));
  fireEvent.click(screen.getByRole('button',{name:'新建智能体'}));
  await screen.findByRole('textbox',{name:'名称'});
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  await waitFor(()=>assert.ok(resolveDetail));
  assert.ok(screen.getByRole('region',{name:'智能体编辑器'}));
  assert.equal(screen.getByRole('button',{name:'正在保存…'}).disabled,true);
  await act(async()=>resolveDetail({configuration:createdConfiguration,data:createdConfiguration,version:'v2',global_model_name:'fixture-model'}));
  await screen.findByText('智能体已保存。');
  assert.equal(screen.getByRole('textbox',{name:'名称'}).value,'新智能体');
  fireEvent.click(screen.getByRole('button',{name:'返回预览'}));
  assert.ok(await screen.findByRole('heading',{name:'新智能体',level:1}));
  assert.equal(screen.queryByRole('region',{name:'智能体编辑器'}),null);
});

test('迟到的复制响应不覆盖后发的新建草稿或带入来源能力',async()=>{
  const reads=[],writes=[];
  const snapshot={configuration:{...assistant,model_name:null},data:assistant,version:'v1',global_model_name:'fixture-model'};
  const session={
    listAgents:async()=>({data:[assistant],default_agent_id:assistant.id}),
    getAgent:()=>new Promise(resolve=>reads.push(resolve)),
    saveAgent:async()=>{throw new Error('不应更新来源');},
    createAgent:async request=>{writes.push(request);return {agent_id:'server-created-agent'};},
  };
  render(React.createElement(AgentsWorkspace,{session}));
  fireEvent.click(await screen.findByRole('button',{name:'复制智能体'}));
  fireEvent.click(screen.getByRole('button',{name:'新建智能体'}));
  await act(async()=>reads[1](snapshot));
  fireEvent.change(screen.getByRole('textbox',{name:'名称'}),{target:{value:'干净的新助手'}});
  await act(async()=>reads[0](snapshot));
  assert.equal(screen.getByRole('textbox',{name:'名称'}).value,'干净的新助手');
  assert.ok(screen.getByText('未选择普通工具'));
  assert.match(screen.getByText(/general \/ bash/).textContent,/未开启/);
  assert.equal(screen.getByRole('switch',{name:'自动压缩上下文'}).checked,true);
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  await waitFor(()=>assert.equal(reads.length,3));
  const configuration={...snapshot.configuration,...writes[0].configuration,id:'server-created-agent',is_builtin:false,tools:[],delegation_enabled:false};
  await act(async()=>reads[2]({...snapshot,configuration,data:previewAgentConfiguration(configuration)}));
  await screen.findByText('智能体已保存。');
  assert.equal(screen.getByRole('textbox',{name:'名称'}).value,'干净的新助手');
  assert.ok(screen.getByRole('region',{name:'智能体编辑器'}));
  assert.equal(writes.length,1);
  assert.equal(writes[0].source_agent_id,undefined);
});

test('进入选中默认，按全部分类搜索并切换是否隐藏禁用智能体', async () => {
  const requests=[];
  const session={listAgents:async()=>{requests.push('list');return {data:[{...assistant,id:'other',name:'审阅助手',description:'检查代码',is_builtin:false,is_enabled:false,system_prompt:'',delegation_enabled:false},assistant],default_agent_id:assistant.id};}};
  render(React.createElement(AgentsWorkspace,{session}));
  const preview=await screen.findByRole('region',{name:'智能体预览'});
  assert.ok(await within(preview).findByRole('heading',{name:'内置助手',level:1}));
  const list=screen.getByRole('list',{name:'已保存智能体'});
  assert.match(within(list).getAllByRole('button')[0].textContent,/内置助手/);
  assert.ok(within(preview).getByRole('heading',{name:'工作方式'}));
  assert.ok(within(preview).getByText('fixture-model'));
  assert.ok(within(preview).getByText('bash、write_file 需批准或拒绝'));
  const classification=within(preview).getByLabelText('add 的分类');
  assert.ok(within(classification).getByText('运行时目录'));
  assert.ok(within(classification).getByText('本地函数'));
  assert.ok(within(classification).getByText('计算'));
  assert.equal(screen.queryByText(/工作目录/),null);
  fireEvent.change(screen.getByRole('searchbox',{name:'搜索智能体'}),{target:{value:'检查代码'}});
  assert.equal(within(list).getAllByRole('button').length,1);
  assert.ok(within(preview).getByRole('heading',{name:'审阅助手',level:1}));
  fireEvent.change(screen.getByRole('searchbox'),{target:{value:''}});
  assert.ok(within(preview).getByRole('heading',{name:'审阅助手',level:1}));
  fireEvent.change(screen.getByRole('searchbox'),{target:{value:'检查代码'}});
  assert.ok(within(preview).getByText('未设置系统指令'));
  assert.equal(screen.queryByRole('textbox'),null);
  assert.equal(screen.queryByRole('button',{name:/删除|测试|保存/}),null);
  const categories=within(screen.getByRole('group',{name:'智能体分类'}));
  assert.ok(categories.getByText('全部 (2)'));
  const hideDisabled=screen.getByRole('switch',{name:'隐藏禁用智能体'});
  fireEvent.click(hideDisabled);
  assert.ok(screen.getByText('没有匹配的智能体。'));
  assert.ok(categories.getByText('全部 (1)'));
  assert.equal(within(preview).queryByRole('heading',{name:'审阅助手'}),null);
  fireEvent.change(screen.getByRole('searchbox'),{target:{value:''}});
  assert.equal(within(list).getAllByRole('button').length,1);
  fireEvent.click(hideDisabled);
  assert.equal(within(list).getAllByRole('button').length,2);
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

browser.window.HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','');};
browser.window.HTMLDialogElement.prototype.close=function(){this.removeAttribute('open');};
test('进入智能体工作区先检查遗留测试，失败重试后才开放测试入口',async()=>{
  const configuration={...assistant,model_name:null};
  const cleanups=[];
  const session={
    listAgents:async()=>({data:[assistant],default_agent_id:assistant.id,version:'v1'}),
    getAgent:async()=>({configuration,version:'v1',global_model_name:'fixture-model'}),
    saveAgent:async()=>({configuration,version:'v1',global_model_name:'fixture-model'}),
    closeRemainingAgentTests:()=>new Promise((resolve,reject)=>cleanups.push({resolve,reject})),
  };
  const mount=()=>render(React.createElement(React.StrictMode,null,React.createElement(AgentsWorkspace,{session})));
  const view=mount();
  fireEvent.click(await screen.findByRole('button',{name:'编辑智能体'}));
  await screen.findByRole('textbox',{name:'名称'});
  assert.ok(screen.getByText('正在清理上次测试…'));
  assert.equal(cleanups.length,1);
  assert.equal(screen.queryByRole('button',{name:'打开智能体测试'}),null);
  await act(async()=>cleanups[0].reject(new Error('旧测试还在执行')));
  assert.match(screen.getByRole('alert').textContent,/旧测试还在执行/);
  fireEvent.click(screen.getByRole('button',{name:'重试清理测试'}));
  await waitFor(()=>assert.equal(cleanups.length,2));
  await act(async()=>cleanups[1].resolve());
  await screen.findByRole('button',{name:'打开智能体测试'});

  view.unmount();
  mount();
  assert.equal(cleanups.length,3);
  await act(async()=>cleanups[2].resolve());
});

test('新建保存未返回时收到退出请求，保存失败后仍可取消并再次请求退出',async()=>{
  const configuration={...assistant,model_name:null};
  let rejectCreation;
  const session={
    listAgents:async()=>({data:[assistant],default_agent_id:assistant.id,version:'v1'}),
    getAgent:async()=>({configuration,version:'v1',global_model_name:'fixture-model'}),
    saveAgent:async()=>({configuration,version:'v1',global_model_name:'fixture-model'}),
    createAgent:()=>new Promise((_resolve,reject)=>{rejectCreation=reject;}),
  };
  const workspaceRef=React.createRef();
  const responses=[];
  const requestExit=()=>workspaceRef.current.requestLeave(()=>responses.push('exit'),()=>responses.push('stay'));
  render(React.createElement(AgentsWorkspace,{session,ref:workspaceRef}));
  await waitFor(()=>assert.equal(screen.getByRole('button',{name:'新建智能体'}).disabled,false));
  fireEvent.click(screen.getByRole('button',{name:'新建智能体'}));
  fireEvent.change(await screen.findByRole('textbox',{name:'名称'}),{target:{value:'未保存草稿'}});
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  act(requestExit);
  assert.deepEqual(responses,[]);
  await act(async()=>rejectCreation(new BackendRequestError(422,'创建失败',null)));
  await screen.findByRole('dialog',{name:'创建智能体失败'});
  fireEvent.click(screen.getByRole('button',{name:'继续编辑'}));
  assert.deepEqual(responses,['stay']);
  assert.equal(screen.getByRole('textbox',{name:'名称'}).value,'未保存草稿');
  act(requestExit);
  await screen.findByRole('dialog',{name:'未保存的智能体配置'});
  fireEvent.click(screen.getByRole('button',{name:'放弃并离开'}));
  await waitFor(()=>assert.deepEqual(responses,['stay','exit']));
});

test('编辑隐藏列表，保存失败保留草稿，未保存返回保护及保存成功预览',async()=>{
  let configurationSnapshot={...assistant,model_name:null};let rejectSave=true;
  const session={
    listAgents:async()=>({data:[previewAgentConfiguration(configurationSnapshot)],default_agent_id:assistant.id,version:'v1'}),
    getAgent:async()=>({configuration:configurationSnapshot,version:'v1',global_model_name:'fixture-model'}),
    saveAgent:async(id,configuration)=>{if(rejectSave)throw new Error('连接丢失');configurationSnapshot={...configurationSnapshot,...configuration};return {configuration:configurationSnapshot,version:'v2',global_model_name:'fixture-model'};},
  };
  render(React.createElement(AgentsWorkspace,{session}));
  fireEvent.click(await screen.findByRole('button',{name:'编辑智能体'}));
  const name=await screen.findByRole('textbox',{name:'名称'});
  assert.equal(screen.queryByLabelText('智能体列表'),null);
  fireEvent.change(name,{target:{value:'新名称'}});
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  assert.match((await screen.findByRole('alert')).textContent,/连接丢失/);
  assert.equal(name.value,'新名称');
  assert.ok(screen.getByRole('button',{name:'核实保存结果'}));
  fireEvent.click(screen.getByRole('button',{name:'核实保存结果'}));
  await screen.findByText(/本次修改尚未保存/);
  fireEvent.click(screen.getByRole('button',{name:'返回预览'}));
  assert.ok(screen.getByRole('dialog',{name:'未保存的智能体配置'}));
  fireEvent.click(screen.getByRole('button',{name:'继续编辑'}));
  assert.equal(screen.getByRole('textbox',{name:'名称'}).value,'新名称');
  rejectSave=false;
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  await screen.findByText('智能体已保存。');
  fireEvent.click(screen.getByRole('button',{name:'返回预览'}));
  assert.ok(await screen.findByRole('heading',{name:'新名称',level:1}));
});

test('字段校验、模型覆盖与继承，以及外部导航的保存和放弃选择',async()=>{
  let configurationSnapshot={...assistant,model_name:null};
  const writes=[];
  let rejectSave=true;
  const session={
    listAgents:async()=>({data:[previewAgentConfiguration(configurationSnapshot)],default_agent_id:assistant.id}),
    getAgent:async()=>({configuration:configurationSnapshot,version:'v1',global_model_name:'fixture-model'}),
    saveAgent:async(id,configuration)=>{
      writes.push(configuration);
      if(rejectSave)throw new BackendRequestError(422,'字段校验失败',null);
      configurationSnapshot={...configurationSnapshot,...configuration};
      return {configuration:configurationSnapshot,version:'v2',global_model_name:'fixture-model'};
    },
  };
  const workspaceRef=React.createRef();
  let navigationCount=0;
  render(React.createElement(React.Fragment,null,
    React.createElement('button',{onClick:()=>workspaceRef.current.requestLeave(()=>navigationCount++)},'切换页面'),
    React.createElement(AgentsWorkspace,{session,ref:workspaceRef}),
  ));
  fireEvent.click(await screen.findByRole('button',{name:'编辑智能体'}));
  const name=await screen.findByRole('textbox',{name:'名称'});
  fireEvent.change(name,{target:{value:'   '}});
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  assert.match(screen.getByRole('alert').textContent,/不能为空白/);
  assert.equal(writes.length,0);
  fireEvent.change(name,{target:{value:'配置助手'}});
  fireEvent.click(screen.getByRole('checkbox',{name:'继承全局模型'}));
  fireEvent.change(screen.getByRole('textbox',{name:'模型名称'}),{target:{value:'  '}});
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  assert.equal(writes.length,0);
  fireEvent.change(screen.getByRole('textbox',{name:'模型名称'}),{target:{value:'custom-model'}});
  assert.ok(screen.getByText('openai / custom-model'));
  fireEvent.click(screen.getByRole('checkbox',{name:'继承全局模型'}));
  assert.equal(screen.queryByRole('textbox',{name:'模型名称'}),null);
  assert.ok(screen.getByText('openai / fixture-model'));
  fireEvent.change(screen.getByRole('textbox',{name:'系统指令'}),{target:{value:'# 新指令\n\n原文'}});
  fireEvent.click(screen.getByRole('button',{name:'预览 Markdown'}));
  assert.ok(screen.getByRole('heading',{name:'新指令'}));
  fireEvent.click(screen.getByRole('button',{name:'切换页面'}));
  assert.equal(navigationCount,0);
  fireEvent.click(screen.getByRole('button',{name:'继续编辑'}));
  assert.equal(screen.queryByRole('dialog'),null);
  fireEvent.click(screen.getByRole('button',{name:'切换页面'}));
  fireEvent.click(screen.getByRole('button',{name:'保存并离开'}));
  assert.match((await screen.findByRole('alert')).textContent,/字段校验失败/);
  assert.equal(navigationCount,0);
  assert.ok(screen.getByRole('dialog',{name:'未保存的智能体配置'}));
  rejectSave=false;
  fireEvent.click(screen.getByRole('button',{name:'保存并离开'}));
  await waitFor(()=>assert.equal(navigationCount,1));
  assert.equal(configurationSnapshot.model_name,null);
  assert.equal(configurationSnapshot.system_prompt,'# 新指令\n\n原文');
  fireEvent.click(screen.getByRole('button',{name:'返回预览'}));
  assert.ok(await screen.findByRole('heading',{name:'配置助手',level:1}));
  fireEvent.click(screen.getByRole('button',{name:'编辑智能体'}));
  fireEvent.change(await screen.findByRole('textbox',{name:'名称'}),{target:{value:'放弃此名称'}});
  fireEvent.click(screen.getByRole('button',{name:'返回预览'}));
  fireEvent.click(screen.getByRole('button',{name:'放弃并离开'}));
  assert.ok(await screen.findByRole('heading',{name:'配置助手',level:1}));
  assert.equal(configurationSnapshot.name,'配置助手');
  assert.equal(writes.length,2);
});

for(const hasFurtherEdit of [false,true]) test(`保存响应丢失后${hasFurtherEdit?'继续编辑仍保护草稿':'读取核实成功'}，不重复提交`,async()=>{
  let configurationSnapshot={...assistant,model_name:null};
  let saveCount=0;
  const session={
    listAgents:async()=>({data:[previewAgentConfiguration(configurationSnapshot)],default_agent_id:assistant.id}),
    getAgent:async()=>({configuration:configurationSnapshot,version:saveCount?'v2':'v1',global_model_name:'fixture-model'}),
    saveAgent:async(id,configuration)=>{saveCount++;configurationSnapshot={...configurationSnapshot,...configuration};throw new Error('保存响应丢失');},
  };
  render(React.createElement(AgentsWorkspace,{session}));
  fireEvent.click(await screen.findByRole('button',{name:'编辑智能体'}));
  fireEvent.change(await screen.findByRole('textbox',{name:'名称'}),{target:{value:'实际已保存'}});
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  assert.match((await screen.findByRole('alert')).textContent,/保存结果待核实/);
  assert.equal(screen.getByRole('button',{name:'保存智能体'}).disabled,true);
  fireEvent.click(screen.getByRole('button',{name:'返回预览'}));
  assert.equal(screen.getByRole('button',{name:'保存并离开'}).disabled,true);
  fireEvent.click(screen.getByRole('button',{name:'继续编辑'}));
  if(hasFurtherEdit)fireEvent.change(screen.getByRole('textbox',{name:'名称'}),{target:{value:assistant.name}});
  fireEvent.click(screen.getByRole('button',{name:'核实保存结果'}));
  if(hasFurtherEdit){
    await screen.findByText(/本次修改尚未保存/);
    assert.equal(screen.getByRole('textbox',{name:'名称'}).value,assistant.name);
    fireEvent.click(screen.getByRole('button',{name:'返回预览'}));
    assert.ok(screen.getByRole('dialog',{name:'未保存的智能体配置'}));
    fireEvent.click(screen.getByRole('button',{name:'继续编辑'}));
    fireEvent.change(screen.getByRole('textbox',{name:'名称'}),{target:{value:'实际已保存'}});
  } else await screen.findByText('智能体已保存。');
  fireEvent.click(screen.getByRole('button',{name:'返回预览'}));
  assert.ok(await screen.findByRole('heading',{name:'实际已保存',level:1}));
  assert.equal(saveCount,1);
});
