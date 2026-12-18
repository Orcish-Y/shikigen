import assert from 'node:assert/strict';
import test from 'node:test';
import {isToolPreview} from '../src/tool-catalog.ts';
import {BackendClient} from '../src/backend-client.ts';

const tool={catalog:'tool_library',id:'stable-id',name:'search',kind:'http',tags:['mcp','搜索'],unavailable_reason:null};

test('工具分类按独立维度验证，标签不能替代目录和执行类型',()=> {
  assert.equal(isToolPreview(tool),true);
  assert.equal(isToolPreview({...tool,kind:null,unavailable_reason:'工具已删除'}),true);
  for (const invalid of [
    {...tool,catalog:'mcp'}, {...tool,catalog:['runtime','tool_library']},
    {...tool,kind:['http','mcp']}, {...tool,kind:'codeblock'},
    {...tool,tags:'搜索'}, {...tool,tags:[' ']}, {...tool,tags:[123]},
    {source:'builtin',id:'stable-id',name:'search'},
  ]) assert.equal(isToolPreview(invalid),false);
});

test('工具选择目录使用公开只读入口，并校验展示与来源字段',async()=>{
  const option={...tool,display_name:'资料检索',description:'查询资料',connection_id:null,remote_name:null};
  let response={data:[option],unavailable_reason:null};
  const requests=[];
  const client=new BackendClient(async(url,request)=>{requests.push([url,request?.method??'GET']);return Response.json(response);});
  client.update({revision:1,startup_id:'tool-catalog',base_url:'http://127.0.0.1:8123',state:'ready',can_retry:false,error:null});
  assert.deepEqual((await client.session.listTools()).data,[option]);
  assert.deepEqual(requests,[['http://127.0.0.1:8123/api/tools','GET']]);
  for(const invalid of [{...option,display_name:{}},{...option,connection_id:4},{...option,remote_name:[]},{...option,description:null}]){
    response={data:[invalid],unavailable_reason:null};
    await assert.rejects(client.session.listTools(),/工具目录格式无效/);
  }
  client.update(null);
});

test('智能体客户端接收模型名称和分类元数据，拒绝无效响应',async()=> {
  let selectedTool=tool;
  let selectedModelName='fixture';
  const assistant={id:'assistant',name:'助手',description:'',icon:null,system_prompt:null,model_name:'fixture',
    model_provider:'fixture',is_enabled:true,is_builtin:false,is_deleted:false,
    delegation_enabled:false,auto_compaction_enabled:true,tools:[tool],approval_tools:[]};
  const client=new BackendClient(async()=>Response.json({version:'v1',data:[{...assistant,model_name:selectedModelName,tools:[selectedTool]}],default_agent_id:assistant.id}));
  client.update({revision:1,startup_id:'classification',base_url:'http://127.0.0.1:8123',state:'ready',can_retry:false,error:null});
  assert.deepEqual((await client.session.listAgents()).data[0].tools,[tool]);
  assert.equal((await client.session.listAgents()).data[0].model_name,'fixture');
  assistant.auto_compaction_enabled='false';
  await assert.rejects(client.session.listAgents(),/智能体配置格式无效/);
  assistant.auto_compaction_enabled=false;
  assert.equal((await client.session.listAgents()).data[0].auto_compaction_enabled,false);
  for (const invalidModelName of [null,' ']) {
    selectedModelName=invalidModelName;
    await assert.rejects(client.session.listAgents(),/智能体配置格式无效/);
  }
  selectedModelName='fixture';
  selectedTool={...tool,tags:'搜索'};
  await assert.rejects(client.session.listAgents(),/智能体配置格式无效/);
  client.update(null);
});
