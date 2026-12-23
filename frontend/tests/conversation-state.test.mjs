import { selectConversationWhenListed } from './helpers/select-conversation.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { BackendClient } from '../src/backend-client.ts';
import { ConversationStore } from '../src/conversation-state.ts';

const ready = (revision, startup_id = 'first') => ({revision, startup_id,
  base_url:`http://127.0.0.1:${revision}`, state:'ready', can_retry:false, error:null});
const thread = id => ({id, title:null, user_id:null, run_id:null, run_status:null, created_at:'2026-10-04T00:00:00Z', updated_at:'2026-10-04T00:00:00Z'});
const message = (thread_id, text, status = 'completed') => ({id:1, thread_id, run_id:`run-${thread_id}`,
  run_status:status, seq:2, event_type:'human_message', category:'message', event_key:'human:m',
  metadata:{source:'history'}, created_at:'2026-10-04T00:00:00Z',
  content:{type:'human', message_id:`m-${thread_id}`, content:text}});
async function until(probe) {
  for (let i = 0; i < 100; i++) {
    if (probe()) return;
    await new Promise(resolve => setImmediate(resolve));
  }
  assert.fail('会话状态未就绪');
}

test('deleted agent history remains readable while sending is blocked without a write request', async () => {
  const paths = [];
  const deletedThread={...thread('t'),agent_id:'deleted',agent_name:'旧助手',agent_is_deleted:true};
  const client = new BackendClient(async (url, options) => {
    const path = new URL(url).pathname;
    paths.push(path);
    assert.notEqual(options?.method, 'POST');
    if (path === '/api/threads') return Response.json({data:[deletedThread],next_cursor:null});
    if (path === '/api/threads/t') return Response.json({data:deletedThread});
    if (path.endsWith('/messages')) return Response.json({data:[message('t','历史正文')]});
    if (path.endsWith('/runs/run-t')) return Response.json({data:{id:'run-t',thread_id:'t',status:'completed',usage:null}});
    assert.fail(path);
  });
  const store = new ConversationStore();
  selectConversationWhenListed(store,'t');
  client.update(ready(1));
  store.setSession(client.session);
  await until(() => store.getSnapshot().views.t?.verified);
  store.updateDraft('保留草稿');
  assert.equal(store.getSnapshot().views.t.messages[0].content.content,'历史正文');
  assert.equal(store.canSend(),false);
  assert.equal(await store.send('不应发送'),false);
  assert.equal(store.getSnapshot().drafts.t,'保留草稿');
  assert.ok(paths.includes('/api/threads/t/messages'));
  assert.ok(paths.includes('/api/threads/t'));
  store.setSession(null);
  client.update(null);
});

test('confirmed deletion updates a selected older conversation and survives stale list results', async () => {
  const olderThread={...thread('older'),agent_id:'removed-agent',agent_name:'旧助手',agent_is_deleted:false};
  const firstPage=Array.from({length:20},(_,index)=>({
    ...thread(`thread-${index}`),agent_id:'other-agent',agent_is_deleted:false,
  }));
  const client=new BackendClient(async(url,init)=>{
    const request=new URL(url);
    assert.notEqual(init?.method,'POST');
    if(request.pathname==='/api/threads')return request.searchParams.has('cursor')
      ? Response.json({data:[olderThread],next_cursor:null})
      : Response.json({data:firstPage,next_cursor:'older-page'});
    if(request.pathname.endsWith('/messages'))return Response.json({data:[message('older','可读历史')]});
    if(request.pathname.endsWith('/runs/run-older'))return Response.json({data:{id:'run-older',thread_id:'older',status:'completed',usage:null}});
    assert.fail(request.pathname);
  });
  const store=new ConversationStore();
  client.update(ready(1));
  store.setSession(client.session);
  try {
    await until(()=>store.getSnapshot().listLoaded);
    await store.loadMore();
    store.select('older');
    await until(()=>store.getSnapshot().views.older?.verified);
    assert.equal(store.canSend(),true);
    store.observeAgentDeletion(client.session,'removed-agent',true);
    await until(()=>!store.getSnapshot().listing && store.getSnapshot().views.older?.verified);
    await store.loadMore();
    const history=store.getSnapshot();
    assert.equal(history.activeId,'older');
    assert.equal(history.views.older.messages[0].content.content,'可读历史');
    assert.equal(history.threads.find(thread=>thread.id==='older').agent_is_deleted,true);
    assert.equal(history.threads.find(thread=>thread.id==='thread-0').agent_is_deleted,false);
    assert.equal(await store.send('已删除，不发送'),false);
  } finally {
    store.setSession(null);
    client.update(null);
  }
});

for(const useDefaultAgent of [false,true])test(`a late ${useDefaultAgent?'default':'explicit'} creation preserves an agent deletion during a failed list refresh`, async () => {
  let finishCreation, isListUnavailable=false;
  const sendRequests=[];
  const client=new BackendClient(async(url,init)=>{
    const path=new URL(url).pathname;
    if(path==='/api/threads' && init.method==='POST')return new Promise(resolve=>{finishCreation=resolve;});
    if(init.method==='POST') {
      sendRequests.push(path);
      return new Response('deleted agent',{status:409});
    }
    if(path==='/api/threads')return isListUnavailable?new Response('unavailable',{status:503}):Response.json({data:[],next_cursor:null});
    if(path==='/api/threads/late')return Response.json({data:{...thread('late'),agent_id:'old-agent',agent_name:'旧助手',agent_icon:null,agent_is_deleted:true}});
    if(path==='/api/threads/late/messages')return Response.json({data:[]});
    assert.fail(path);
  });
  const store=new ConversationStore();
  client.update(ready(1));
  store.setSession(client.session);
  store.setVisible(true);
  try {
    await until(()=>store.getSnapshot().listLoaded && store.canCreate());
    const firstMessage={text:'保留待发送草稿',version:1};
    if(useDefaultAgent)store.updateDraft(firstMessage.text);
    const creation=useDefaultAgent?store.create(firstMessage):store.create(undefined,{id:'old-agent',name:'旧助手',icon:null});
    await until(()=>finishCreation);
    isListUnavailable=true;
    store.observeAgentDeletion(client.session,'old-agent',true);
    finishCreation(Response.json({thread_id:'late'}));
    await creation;
    await until(()=>store.getSnapshot().views.late?.verified);
    assert.equal(store.getSnapshot().threads[0].agent_is_deleted,true);
    assert.equal(store.canSend(),false);
    assert.deepEqual(sendRequests,[]);
    if(useDefaultAgent)assert.equal(store.getSnapshot().drafts.late,firstMessage.text);
  } finally {
    store.setSession(null);
    client.update(null);
  }
});

test('没有会话时手输压缩命令保留草稿，普通消息仍可创建会话', async () => {
  const requests=[];
  const client=new BackendClient(async (url,init)=>{
    if(init.method==='POST') requests.push(url);
    return Response.json({data:[],next_cursor:null});
  });
  const store=new ConversationStore();
  client.update(ready(1));
  store.setSession(client.session);
  try {
    await until(()=>store.getSnapshot().listLoaded && store.canCreate());
    store.updateDraft('/compact');
    assert.equal(store.send('/compact'),false);
    assert.equal(store.getSnapshot().newConversationDraft,'/compact');
    assert.deepEqual(requests,[]);
    assert.equal(store.send('/compactly'),true);
    await until(()=>requests.length===1);
  } finally {store.setSession(null);client.update(null);}
});

test('重开已继续对话的会话时，恢复旧命令结果且不影响当前发送', async () => {
  const requests=[];
  const client=new BackendClient(async (url,init)=>{
    const path=new URL(url).pathname;
    if(path==='/api/threads') return Response.json({data:[thread('t')],next_cursor:null});
    if(path.endsWith('/messages')) return Response.json({data:[
      {...message('t','/compact'),run_id:'old'},
      {...message('t','继续'),id:2,seq:6,event_key:'human:next',content:{type:'human',message_id:'next',content:'继续'}},
    ]});
    if(path.endsWith('/runs/old/events')) return Response.json({data:[{
      seq:3,created_at:'2026-10-04T00:00:00Z',category:'compaction',event_type:'completed',
      payload:{compaction_id:'first',tokens_before:100,tokens_after:70},
    }]});
    if(init.method==='POST') {
      requests.push(JSON.parse(init.body));
      return new Response('busy',{status:409});
    }
    return Response.json({data:{id:'run-t',thread_id:'t',status:'completed'}});
  });
  const store=new ConversationStore(); selectConversationWhenListed(store,'t');
  client.update(ready(1)); store.setSession(client.session);
  try {
    await until(()=>store.getSnapshot().views.t?.events.old && store.canSend());
    assert.equal(store.getSnapshot().views.t.events.old[0].payload.compaction_id,'first');
    assert.equal(store.getSnapshot().views.t.run.run_id,'run-t');
    assert.equal(store.compactContext(),true);
    await until(()=>requests.length===1);
    assert.deepEqual(requests,[{message:'/compact'}]);
  } finally {store.setSession(null);client.update(null);}
});

test('恢复会话时按最后一次手动压缩结果拦截，未采用时允许重试', async () => {
  const requests=[];
  const client = new BackendClient(async (url,init) => {
    const path=new URL(url).pathname;
    if(path==='/api/threads') return Response.json({data:[thread('a'),thread('b')],next_cursor:null});
    const id=path.split('/')[3];
    const run={thread_id:id,run_id:'run-'+id,status:'completed'};
    if(init.method==='POST'){
      requests.push([id,JSON.parse(init.body).message]);
      return new Response('busy',{status:409});
    }
    if(path.endsWith('/messages')) return Response.json({data:[message(id,'/compact 原指引')]});
    const result={seq:3,created_at:'2026-10-04T00:00:00Z',category:'compaction',
      event_type:id==='a'?'completed':'unchanged',payload:{compaction_id:'c-'+id,tokens_before:100,tokens_after:50,
      ...(id==='b'?{reason:'未缩小'}:{})}};
    if(path.endsWith('/events')) return Response.json({data:[result]});
    if(path.endsWith('/stream')) return new Response(
      'event: metadata\ndata: '+JSON.stringify(run)+'\n\nevent: event\ndata: '+JSON.stringify(result)+'\n\n',
      {headers:{'Content-Type':'text/event-stream'}});
    return Response.json({data:{id:run.run_id,thread_id:id,status:'completed'}});
  });
  const store=new ConversationStore(); selectConversationWhenListed(store,'a');
  client.update(ready(1));
  store.setSession(client.session);
  try {
    await until(()=>store.getSnapshot().activeId==='a' && store.canSend());
    store.updateDraft('原草稿');
    assert.equal(store.send('/compact 新指引'),false);
    assert.equal(store.compactContext(),false);
    assert.equal(store.getSnapshot().drafts.a,'原草稿');
    assert.deepEqual(requests,[]);
    store.select('b');
    await until(()=>store.getSnapshot().activeId==='b' && store.canSend());
    assert.equal(store.compactContext(),true);
    await until(()=>requests.length===1);
    assert.deepEqual(requests,[['b','/compact']]);
  } finally {store.setSession(null);client.update(null);}
});

test('opening a terminal conversation preserves complete facts, selection and drafts across a host lease change', async () => {
  const paths = [];
  const client = new BackendClient(async url => {
    const path = new URL(url).pathname;
    paths.push(path);
    if (path === '/api/threads') return Response.json({data:[thread('t')], next_cursor:null});
    if (path.endsWith('/messages')) return Response.json({data:[message('t', '已保存正文')]});
    if (path.endsWith('/runs/run-t')) return Response.json({data:{id:'run-t', thread_id:'t', status:'completed', usage:null}});
    assert.fail(`终态不应开启观察：${path}`);
  });
  const store = new ConversationStore(); selectConversationWhenListed(store, 't');
  store.updateDraft('没有会话的输入');
  assert.deepEqual(store.getSnapshot().drafts, {});
  client.update(ready(1));
  store.setSession(client.session);
  await until(() => store.getSnapshot().views.t?.verified);
  store.updateDraft('保留我的草稿\n  缩进');
  const unsubscribe = store.subscribe(() => {});
  unsubscribe(); // Workspace 离开不会销毁应用持有的数据。
  client.update(null);
  store.setSession(null);
  assert.equal(store.getSnapshot().activeId, 't');
  assert.deepEqual(store.getSnapshot().views.t.messages, [message('t', '已保存正文')]);
  assert.equal(store.getSnapshot().drafts.t, '保留我的草稿\n  缩进');
  assert.equal(store.canSend(), false);
  client.update(ready(3, 'restarted'));
  store.setSession(client.session);
  await until(() => store.getSnapshot().views.t?.verified);
  assert.equal(store.getSnapshot().activeId, 't');
  assert.equal(store.getSnapshot().drafts.t, '保留我的草稿\n  缩进');
  assert.equal(store.getSnapshot().views.t.run.status, 'completed');
  assert.equal(store.canSend(), true);
  assert.ok(paths.includes('/api/threads/t/runs/run-t'));
  store.setSession(null);
  client.update(null);
});

test('late history from a previous selection cannot replace the selected conversation or its draft', async () => {
  let release;
  const client = new BackendClient(async url => {
    const path = new URL(url).pathname;
    if (path === '/api/threads') return Response.json({data:[thread('a'), thread('b')], next_cursor:null});
    if (path === '/api/threads/a/messages') return {
      ok:true, json: () => new Promise(resolve => release = resolve),
    };
    if (path === '/api/threads/b/messages') return Response.json({data:[]});
    assert.fail(path);
  });
  const store = new ConversationStore(); selectConversationWhenListed(store, 'a');
  client.update(ready(1));
  store.setSession(client.session);
  await until(() => release);
  assert.equal(store.getSnapshot().views.a.history, 'loading');
  assert.equal(store.canSend(), false);
  store.select('b');
  store.updateDraft('b 的文字');
  await until(() => store.getSnapshot().views.b?.verified);
  release({data:[message('a', '迟到正文')]});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(store.getSnapshot().activeId, 'b');
  assert.deepEqual(store.getSnapshot().views.b.messages, []);
  assert.equal(store.getSnapshot().views.b.run, null);
  assert.equal(store.getSnapshot().drafts.b, 'b 的文字');
  assert.equal(store.canSend(), true);
  store.setSession(null);
  client.update(null);
});

test('a confirmed creation is retained after list failure and does not steal a newer selection', async () => {
  let release, failList = false, posts = 0;
  const client = new BackendClient(async (url, init) => {
    if (init.method === 'POST') {
      posts++;
      return new Promise(resolve => release = resolve);
    }
    if (url.endsWith('/messages')) return Response.json({data:[]});
    if (failList) return new Response('temporarily unavailable', {status:503});
    return Response.json({data:[thread('a'), thread('b')], next_cursor:null});
  });
  const store = new ConversationStore(); selectConversationWhenListed(store, 'a');
  client.update(ready(1));
  store.setSession(client.session);
  await until(() => store.getSnapshot().views.a?.verified);
  const create = store.create();
  await until(() => release);
  store.select('b');
  store.updateDraft('继续这段对话');
  failList = true;
  release(Response.json({thread_id:'new'}));
  await create;
  await until(() => !store.getSnapshot().listing);
  assert.equal(store.getSnapshot().activeId, 'b');
  assert.ok(store.getSnapshot().threads.some(item => item.id === 'new'));
  assert.equal(store.getSnapshot().drafts.b, '继续这段对话');
  assert.match(store.getSnapshot().notice, /已创建/);
  assert.match(store.getSnapshot().listError.message, /列表/);
  assert.equal(posts, 1);
  store.setSession(null);
  client.update(null);
});

const stream = (frames, keepOpen = false) => {
  const text = frames.map(([event, data]) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`).join('');
  const body = keepOpen ? new ReadableStream({start(controller) {controller.enqueue(new TextEncoder().encode(text));}}) : text;
  return new Response(body, {headers:{'content-type':'text/event-stream'}});
};

test('verifying a failed agent deletion refreshes a cancelled approval while retaining the agent', async () => {
  const checkpoint={configurable:{thread_id:'t',checkpoint_ns:'',checkpoint_id:'pause'}};
  const request={status:'required',checkpoint,interrupts:[{id:'approval',namespace:'',value:{
    action_requests:[{name:'write_file',args:{path:'test.txt'}}],review_configs:[{action_name:'write_file',allowed_decisions:['approve','reject']}],
  }}]};
  const required={seq:3,created_at:message('t','').created_at,event_type:'required',category:'approval',payload:request};
  const invalidated={...required,seq:4,event_type:'invalidated',payload:{status:'invalidated',checkpoint,interrupt_ids:['approval'],reason:'run_cancelled'}};
  let status='interrupted';
  const client=new BackendClient(async(url,init)=>{
    assert.notEqual(init.method,'POST');
    const path=new URL(url).pathname;
    if(path==='/api/threads')return Response.json({data:[{...thread('t'),run_id:'run-t',run_status:status,agent_id:'retained',agent_name:'测试助手',agent_is_deleted:false}],next_cursor:null});
    if(path.endsWith('/messages'))return Response.json({data:[message('t','已有任务',status)]});
    if(path.endsWith('/runs/run-t'))return Response.json({data:{id:'run-t',thread_id:'t',status}});
    if(path.endsWith('/events'))return Response.json({data:[required,invalidated]});
    assert.ok(path.endsWith('/stream'),path);
    return stream([['metadata',{thread_id:'t',run_id:'run-t',status}],['event',required]]);
  });
  const store=new ConversationStore();
  selectConversationWhenListed(store,'t');
  client.update(ready(1));
  store.setSession(client.session);
  try {
    await until(()=>store.getSnapshot().views.t?.approval?.verified);
    const identity=store.getSnapshot().views.t.approvalDraft.identity;
    assert.equal(store.canEditApproval(identity),true);
    status='cancelled';
    store.observeAgentDeletion(client.session,'retained',false);
    await until(()=>store.getSnapshot().views.t?.events['run-t']?.some(event=>event.event_type==='invalidated'));
    assert.equal(store.getSnapshot().views.t.run.status,'cancelled');
    assert.equal(store.getSnapshot().threads[0].agent_is_deleted,false);
    assert.equal(store.canEditApproval(identity),false);
    assert.equal(store.canSubmitApproval(identity),false);
  } finally {
    store.setSession(null);
    client.update(null);
  }
});

test('running and interrupted history reopens the existing stream; replay cannot override metadata', async () => {
  for (const status of ['running', 'interrupted']) {
    let observations = 0;
    const client = new BackendClient(async (url, init) => {
      assert.notEqual(init.method, 'POST');
      if (new URL(url).pathname === '/api/threads') return Response.json({data:[thread('t')], next_cursor:null});
      if (url.endsWith('/messages')) return Response.json({data:[message('t', '已有任务', status)]});
      if (url.endsWith('/runs/run-t')) return Response.json({data:{id:'run-t',thread_id:'t',status}});
      observations++;
      assert.ok(url.endsWith('/runs/run-t/stream'));
      return stream([
        ['metadata', {thread_id:'t', run_id:'run-t', status:'running'}],
        ['event', {seq:2, created_at:message('t','').created_at, event_type:'created', category:'message', payload:message('t', '已有任务', status).content}],
        ['event', {seq:4, created_at:message('t','').created_at, event_type:'status_changed', category:'lifecycle', payload:{status:'interrupted'}}],
        ['metadata', {thread_id:'t', run_id:'run-t', status}],
      ], status === 'running');
    });
    const store = new ConversationStore(); selectConversationWhenListed(store, 't');
    client.update(ready(1));
    store.setSession(client.session);
    await until(() => store.getSnapshot().views.t?.verified);
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(store.getSnapshot().views.t.run.status, status);
    assert.deepEqual(store.getSnapshot().views.t.messages, [message('t', '已有任务', status)]);
    assert.equal(store.canSend(), false);
    assert.equal(observations, 1);
    store.setSession(null);
    client.update(null);
  }
});

test('new run metadata does not inherit the previous failed runs error, usage or completion time', async () => {
  let live;
  const client = new BackendClient(async (url, init) => {
    if (init.method === 'POST') return new Response(new ReadableStream({start(controller) {
      live = controller;
      controller.enqueue(new TextEncoder().encode('event: metadata\ndata: {"thread_id":"t","run_id":"new-run","status":"running"}\n\n'));
    }}), {headers:{'content-type':'text/event-stream'}});
    if (new URL(url).pathname === '/api/threads') return Response.json({data:[thread('t')], next_cursor:null});
    if (url.endsWith('/messages')) return Response.json({data:[message('t', '旧任务', 'error')]});
    return Response.json({data:{id:'run-t', thread_id:'t', status:'error', error:'上一轮失败',
      completed_at:'2026-10-04T01:00:00Z', usage:{total_input:90, total_output:9, total_tokens:99}}});
  });
  const store = new ConversationStore(); selectConversationWhenListed(store, 't');
  client.update(ready(1));
  store.setSession(client.session);
  await until(() => store.getSnapshot().activeId && store.canSend());
  store.send('新任务');
  await until(() => store.getSnapshot().views.t.run.run_id === 'new-run');
  assert.deepEqual(store.getSnapshot().views.t.run, {thread_id:'t', run_id:'new-run', status:'running'});
  assert.ok(live);
  store.setSession(null);
  client.update(null);
});

test('normal send remains explicit and committed history is readable after the stream ends', async () => {
  let sent = false, posts = 0;
  const saved = message('t', '正常发送');
  const client = new BackendClient(async (url, init) => {
    if (init.method === 'POST') {
      posts++;
      assert.deepEqual(JSON.parse(init.body), {message:'正常发送'});
      sent = true;
      return stream([
        ['metadata', {thread_id:'t', run_id:'run-t', status:'running'}],
        ['event', {seq:2, created_at:saved.created_at, event_type:'created', category:'message', payload:saved.content}],
        ['metadata', {thread_id:'t', run_id:'run-t', status:'completed'}],
      ]);
    }
    if (new URL(url).pathname === '/api/threads') return Response.json({data:[thread('t')], next_cursor:null});
    if (url.endsWith('/messages')) return Response.json({data:sent ? [saved] : []});
    return Response.json({data:{id:'run-t', thread_id:'t', status:'completed'}});
  });
  const store = new ConversationStore(); selectConversationWhenListed(store, 't');
  client.update(ready(1));
  store.setSession(client.session);
  await until(() => store.getSnapshot().activeId && store.canSend());
  assert.equal(posts, 0);
  assert.equal(store.send('正常发送'), true);
  assert.equal(store.send('重复发送'), false);
  await until(() => store.getSnapshot().activeId && store.canSend());
  assert.deepEqual(store.getSnapshot().views.t.messages, [saved]);
  assert.equal(posts, 1);
  store.setSession(null);
  client.update(null);
});

test('unknown creation outcome only reads the list and does not select a guessed new conversation', async () => {
  for (const reply of [() => { throw new TypeError('connection lost'); }, () => Response.json({thread_id:''})]) {
    let posts = 0, listReads = 0;
    const client = new BackendClient(async (url, init) => {
      if (init.method === 'POST') { posts++; return reply(); }
      if (url.endsWith('/messages')) return Response.json({data:[]});
      listReads++;
      return Response.json({data:listReads === 1 ? [thread('t')] : [thread('new'), thread('t')], next_cursor:null});
    });
    const store = new ConversationStore(); selectConversationWhenListed(store, 't');
    client.update(ready(1));
    store.setSession(client.session);
    await until(() => store.getSnapshot().activeId && store.canSend());
    store.updateDraft('原来的输入');
    await store.create();
    assert.equal(posts, 1);
    assert.equal(listReads, 2);
    assert.equal(store.getSnapshot().activeId, 't');
    assert.equal(store.getSnapshot().drafts.t, '原来的输入');
    assert.match(store.getSnapshot().notice, /创建结果待确认/);
    store.setSession(null);
    client.update(null);
  }
});

test('failed or invalid history is not an empty conversation and keeps previous facts', async () => {
  let mode = 'valid';
  const client = new BackendClient(async url => {
    if (new URL(url).pathname === '/api/threads') return Response.json({data:[thread('t')], next_cursor:null});
    if (url.endsWith('/messages')) {
      if (mode === 'unavailable') return new Response('unavailable', {status:503, headers:{'Retry-After':'1'}});
      return Response.json({data:[message('t', '已加载事实', mode === 'valid' ? 'completed' : 'unknown')]});
    }
    return Response.json({data:{id:'run-t', thread_id:'t', status:'completed'}});
  });
  const store = new ConversationStore(); selectConversationWhenListed(store, 't');
  client.update(ready(1));
  store.setSession(client.session);
  await until(() => store.getSnapshot().activeId && store.canSend());
  for (const next of ['unavailable', 'invalid']) {
    mode = next;
    store.reload();
    await until(() => store.getSnapshot().views.t.history === 'error');
    assert.deepEqual(store.getSnapshot().views.t.messages, [message('t', '已加载事实')]);
    assert.equal(store.getSnapshot().views.t.run.status, 'completed');
    assert.equal(store.canSend(), false);
  }
  store.setSession(null);
  client.update(null);
});
