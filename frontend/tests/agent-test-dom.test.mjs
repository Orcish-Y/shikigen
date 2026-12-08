import assert from 'node:assert/strict';
import test,{afterEach} from 'node:test';
import {JSDOM} from 'jsdom';
const browser=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const name of ['window','document','navigator','HTMLElement','Element','Node','Text','MutationObserver','Event','KeyboardEvent','MouseEvent'])Object.defineProperty(globalThis,name,{configurable:true,value:name==='window'?browser.window:browser.window[name]});
globalThis.ResizeObserver=class{observe(){} disconnect(){}};
globalThis.getComputedStyle=browser.window.getComputedStyle.bind(browser.window);
globalThis.IS_REACT_ACT_ENVIRONMENT=true;
const React=await import('react');
const {render,cleanup,screen,fireEvent,waitFor}=await import('@testing-library/react');
const {AgentTestDrawer}=await import('../src/components/agents/AgentTestDrawer.tsx');
afterEach(cleanup);

test('测试抽屉共用输入，收起和 Esc 保留草稿，清空先等待后端释放',async()=>{
  let closed=false,releaseCloseFn;
  const session={
    createAgentTest:async()=>({test_session_id:'test',thread_id:'thread'}),
    sendAgentTest:async(_testId,_threadId,_submission,receive)=>receive({event:'metadata',data:{thread_id:'thread',run_id:'run',status:'completed',usage_pending:false}}),
    closeAgentTest:async()=>{await new Promise(resolve=>releaseCloseFn=resolve);closed=true;},
  };
  render(React.createElement(AgentTestDrawer,{session,draft:{name:'草稿助手',tools:[],delegation_enabled:false},onBindClose:()=>{}}));
  fireEvent.click(screen.getByRole('button',{name:'打开智能体测试'}));
  assert.ok(screen.getByRole('heading',{name:/草稿助手/}));
  assert.match(screen.getByRole('textbox',{name:'消息草稿'}).getAttribute('aria-describedby'),/feedback/);
  fireEvent.change(screen.getByRole('textbox',{name:'消息草稿'}),{target:{value:'测试输入'}});
  fireEvent.keyDown(document.activeElement,{key:'Escape',isComposing:true});
  assert.ok(screen.queryByRole('complementary',{name:'智能体草稿测试'}));
  fireEvent.keyDown(document.activeElement,{key:'Escape'});
  assert.equal(Boolean(screen.queryByRole('complementary',{name:'智能体草稿测试'})),false);
  assert.equal(document.activeElement.getAttribute('aria-label'),'打开智能体测试');
  fireEvent.click(screen.getByRole('button',{name:'打开智能体测试'}));
  assert.equal(screen.getByRole('textbox',{name:'消息草稿'}).value,'测试输入');
  fireEvent.click(screen.getByRole('button',{name:'发送'}));
  await waitFor(()=>assert.equal(screen.getByRole('textbox',{name:'消息草稿'}).value,''));
  fireEvent.change(screen.getByRole('textbox',{name:'消息草稿'}),{target:{value:'下一轮输入'}});
  fireEvent.click(screen.getByRole('button',{name:'清空并重新测试'}));
  await screen.findByText('正在结束测试…');
  assert.equal(closed,false);
  releaseCloseFn();
  await waitFor(()=>assert.equal(screen.getByRole('textbox',{name:'消息草稿'}).value,''));
  assert.equal(closed,true);
  assert.equal(browser.window.localStorage.length,0);
});

test('发送只携带消息和草稿，发送期间的编辑不会改动本轮请求',async()=>{
  const sendRequests=[];
  let receiveFirstFrameFn;
  const run={thread_id:'thread',run_id:'run',status:'completed',usage_pending:false};
  const session={
    createAgentTest:async()=>({test_session_id:'test',thread_id:'thread'}),
    sendAgentTest:async(_testId,_threadId,request,receive)=>{
      sendRequests.push(request);
      await new Promise(resolve=>receiveFirstFrameFn=resolve);
      receive({event:'metadata',data:run});
    },
    closeAgentTest:async()=>{},
  };
  const originalDraft={name:'原配置',system_prompt:'第一版',tools:[],delegation_enabled:false};
  const view=render(React.createElement(AgentTestDrawer,{session,draft:originalDraft,onBindClose:()=>{}}));
  fireEvent.click(screen.getByRole('button',{name:'打开智能体测试'}));
  fireEvent.change(screen.getByRole('textbox',{name:'消息草稿'}),{target:{value:'第一条消息'}});
  fireEvent.click(screen.getByRole('button',{name:'发送'}));
  await screen.findByRole('button',{name:'确认发送中…'});
  view.rerender(React.createElement(AgentTestDrawer,{session,draft:{...originalDraft,system_prompt:'第二版'},onBindClose:()=>{}}));
  fireEvent.change(screen.getByRole('textbox',{name:'消息草稿'}),{target:{value:'下一条消息'}});
  assert.equal(screen.getByRole('button',{name:'确认发送中…'}).disabled,true);
  assert.deepEqual(sendRequests,[{message:'第一条消息',draft:originalDraft}]);
  receiveFirstFrameFn();
  await screen.findByText(/草稿已修改，下一次发送使用新配置/);
  assert.equal(sendRequests[0].draft.system_prompt,'第一版');
  assert.equal(screen.getByRole('textbox',{name:'消息草稿'}).value,'下一条消息');
});

test('等待取消后的发送流结束才开始下一轮，并保留中止正文',async()=>{
  const firstRun={thread_id:'thread',run_id:'first-run',status:'running'};
  const firstTerminalRun={...firstRun,status:'cancelled'};
  const secondRun={...firstRun,run_id:'second-run'};
  let sends=0,receiveTerminalFrameFn,finishFirstStreamFn,finishCancelRequestFn;
  const session={
    createAgentTest:async()=>({test_session_id:'test',thread_id:'thread'}),
    sendAgentTest:async(_testId,_threadId,_submission,receive,signal)=>{
      if(sends++===0){
        receive({event:'metadata',data:firstRun});
        await new Promise(resolve=>receiveTerminalFrameFn=resolve);
        receive({event:'event',data:{seq:1,created_at:'2026-12-08T01:00:00Z',category:'message',event_type:'created',payload:{message_id:'partial',type:'ai',tool_calls:[],content:'中止前的正文',generation_status:'cancelled'}}});
        receive({event:'metadata',data:firstTerminalRun});
        await new Promise(resolve=>finishFirstStreamFn=resolve);
      }else{
        receive({event:'metadata',data:secondRun});
        await new Promise(resolve=>signal.addEventListener('abort',resolve,{once:true}));
      }
    },
    cancelAgentTest:async()=>{
      await new Promise(resolve=>finishCancelRequestFn=resolve);
      return firstTerminalRun;
    },
    closeAgentTest:async()=>{},
  };
  render(React.createElement(AgentTestDrawer,{session,draft:{name:'草稿助手',tools:[],delegation_enabled:false},onBindClose:()=>{}}));
  fireEvent.click(screen.getByRole('button',{name:'打开智能体测试'}));
  const input=screen.getByRole('textbox',{name:'消息草稿'});
  fireEvent.change(input,{target:{value:'第一轮'}});
  fireEvent.click(screen.getByRole('button',{name:'发送'}));
  fireEvent.click(await screen.findByRole('button',{name:'取消运行'}));
  await React.act(async()=>receiveTerminalFrameFn());
  await screen.findByText('中止前的正文');
  fireEvent.change(input,{target:{value:'第二轮'}});
  assert.equal(screen.getByRole('button',{name:'发送'}).disabled,true);
  await React.act(async()=>finishFirstStreamFn());
  fireEvent.click(screen.getByRole('button',{name:'发送'}));
  await screen.findByRole('button',{name:'取消运行'});
  await React.act(async()=>finishCancelRequestFn());
  assert.equal(sends,2);
  assert.ok(screen.getByRole('button',{name:'取消运行'}));
  assert.ok(screen.getByText('中止前的正文'));
});

test('发送 SSE 直接提供用量和模型失败原因',async()=>{
  const run={thread_id:'thread',run_id:'run',status:'running'};
  const session={
    createAgentTest:async()=>({test_session_id:'test',thread_id:'thread'}),
    sendAgentTest:async(_testId,_threadId,_submission,receive)=>{
      receive({event:'metadata',data:{...run,usage_pending:true}});
      receive({event:'metadata',data:{...run,usage:{total_input:7,total_output:3,total_tokens:10,calls:1}}});
      receive({event:'event',data:{seq:1,created_at:'2026-12-08T01:00:00Z',category:'lifecycle',event_type:'status_changed',payload:{status:'error',message:'模型配置不可用',error_code:'execution_failed'}}});
      receive({event:'metadata',data:{...run,status:'error'}});
    },
    closeAgentTest:async()=>{},
  };
  render(React.createElement(AgentTestDrawer,{session,draft:{name:'草稿助手',tools:[],delegation_enabled:false},onBindClose:()=>{}}));
  fireEvent.click(screen.getByRole('button',{name:'打开智能体测试'}));
  fireEvent.change(screen.getByRole('textbox',{name:'消息草稿'}),{target:{value:'第一轮'}});
  fireEvent.click(screen.getByRole('button',{name:'发送'}));
  await screen.findByText('错误代码：execution_failed');
  assert.ok(screen.getByText('模型配置不可用'));
  assert.ok(screen.getByText('10'));
  assert.ok(screen.getByText('当前用量已保存'));
});

test('创建期间清空等待原请求返回，关闭原测试且不发送',async()=>{
  let creates=0,sends=0,finishCreationFn;
  const closedTests=[];
  const session={
    createAgentTest:async()=>{
      creates++;
      await new Promise(resolve=>finishCreationFn=resolve);
      return {test_session_id:'test',thread_id:'thread'};
    },
    sendAgentTest:async()=>{sends++;},
    closeAgentTest:async testId=>{closedTests.push(testId);},
  };
  render(React.createElement(AgentTestDrawer,{session,draft:{name:'草稿助手',tools:[],delegation_enabled:false},onBindClose:()=>{}}));
  fireEvent.click(screen.getByRole('button',{name:'打开智能体测试'}));
  const input=screen.getByRole('textbox',{name:'消息草稿'});
  fireEvent.change(input,{target:{value:'创建时清空'}});
  fireEvent.click(screen.getByRole('button',{name:'发送'}));
  fireEvent.click(screen.getByRole('button',{name:'清空并重新测试'}));
  assert.equal(creates,1);
  assert.deepEqual(closedTests,[]);
  finishCreationFn();
  await waitFor(()=>assert.equal(input.value,''));
  assert.deepEqual(closedTests,['test']);
  assert.equal(sends,0);
});

test('清空失败时原发送流仍能交付结果',async()=>{
  let sends=0,receiveResultFn;
  const run={thread_id:'thread',run_id:'run',status:'completed'};
  const session={
    createAgentTest:async()=>({test_session_id:'test',thread_id:'thread'}),
    sendAgentTest:async(_testId,_threadId,_submission,receive,signal)=>{
      sends++;
      await new Promise(resolve=>receiveResultFn=resolve);
      signal.throwIfAborted();
      receive({event:'metadata',data:run});
    },
    closeAgentTest:async()=>{throw new Error('暂时无法关闭测试');},
  };
  render(React.createElement(AgentTestDrawer,{session,draft:{name:'草稿助手',tools:[],delegation_enabled:false},onBindClose:()=>{}}));
  fireEvent.click(screen.getByRole('button',{name:'打开智能体测试'}));
  fireEvent.change(screen.getByRole('textbox',{name:'消息草稿'}),{target:{value:'正在发送的消息'}});
  fireEvent.click(screen.getByRole('button',{name:'发送'}));
  await waitFor(()=>assert.equal(sends,1));
  fireEvent.click(screen.getByRole('button',{name:'清空并重新测试'}));
  await screen.findByText(/结束测试失败/);
  receiveResultFn();
  await screen.findByText('已完成');
  assert.equal(sends,1);
});

test('新建保存后保留当前编辑器和测试输入，返回才释放测试',async()=>{
  const {AgentsWorkspace}=await import('../src/components/agents/AgentsWorkspace.tsx');
  const builtin={id:'builtin-assistant',name:'内置助手',icon:'🤖',description:'',system_prompt:null,model_name:null,is_enabled:true,is_builtin:true,is_deleted:false,tools:[],delegation_enabled:false};
  const createPreview=configuration=>({...configuration,model_name:'fixture-model',model_provider:'openai',approval_tools:[],goal_max_continuations:5});
  let savedConfiguration=null,creates=0,defaultAgentId=builtin.id;
  const defaultChanges=[];
  const session={
    listAgents:async()=>({data:[createPreview(builtin),...(savedConfiguration?[createPreview(savedConfiguration)]:[])],default_agent_id:defaultAgentId,version:'v1'}),
    getAgent:async id=>({configuration:id===builtin.id?builtin:savedConfiguration,version:'v1',global_model_name:'fixture-model',data:createPreview(id===builtin.id?builtin:savedConfiguration)}),
    createAgent:async request=>{creates++;savedConfiguration={...builtin,...request.configuration,id:'saved',is_builtin:false};return {agent_id:'saved'};},
    saveAgent:async()=>{throw new Error('无需再次保存');},
    setDefaultAgent:async agentId=>{defaultChanges.push(agentId);defaultAgentId=agentId;},
  };
  render(React.createElement(AgentsWorkspace,{session}));
  await waitFor(()=>assert.equal(screen.getByRole('button',{name:'新建智能体'}).disabled,false));
  fireEvent.click(screen.getByRole('button',{name:'新建智能体'}));
  await screen.findByRole('textbox',{name:'名称'});
  fireEvent.click(screen.getByRole('button',{name:'打开智能体测试'}));
  fireEvent.change(screen.getByRole('textbox',{name:'消息草稿'}),{target:{value:'保存期间保留'}});
  fireEvent.click(screen.getByRole('button',{name:'保存智能体'}));
  await screen.findByText('智能体已保存。');
  assert.ok(screen.getByRole('region',{name:'智能体编辑器'}));
  assert.equal(screen.getByRole('textbox',{name:'消息草稿'}).value,'保存期间保留');
  assert.equal(creates,1);
  fireEvent.click(screen.getByRole('button',{name:'设为默认智能体'}));
  await waitFor(()=>assert.deepEqual(defaultChanges,['saved']));
  await screen.findByText('已设置默认智能体。');
  fireEvent.click(screen.getByRole('button',{name:'返回预览'}));
  await screen.findByRole('heading',{name:'新智能体',level:1});
  assert.equal(screen.queryByRole('region',{name:'智能体编辑器'}),null);
});
