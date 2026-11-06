import assert from 'node:assert/strict';
import test from 'node:test';
import {isAgentToolPreview} from '../src/agent-management.ts';
import {BackendClient} from '../src/backend-client.ts';

const tool={catalog:'tool_library',id:'stable-id',name:'search',kind:'http',tags:['mcp','搜索'],unavailable_reason:null};

test('工具分类按独立维度验证，标签不能替代目录和执行类型',()=> {
  assert.equal(isAgentToolPreview(tool),true);
  assert.equal(isAgentToolPreview({...tool,kind:null,unavailable_reason:'工具已删除'}),true);
  for (const invalid of [
    {...tool,catalog:'mcp'}, {...tool,catalog:['runtime','tool_library']},
    {...tool,kind:['http','mcp']}, {...tool,kind:'codeblock'},
    {...tool,tags:'搜索'}, {...tool,tags:[' ']}, {...tool,tags:[123]},
    {source:'builtin',id:'stable-id',name:'search'},
  ]) assert.equal(isAgentToolPreview(invalid),false);
});

test('智能体客户端接收模型名称和分类元数据，拒绝无效响应',async()=> {
  let selectedTool=tool;
  let selectedModelName='fixture';
  const assistant={id:'assistant',name:'助手',description:'',icon:null,system_prompt:null,model_name:'fixture',
    model_provider:'fixture',is_enabled:true,is_builtin:false,is_deleted:false,
    delegation_enabled:false,tools:[tool],approval_tools:[],goal_max_continuations:5};
  const client=new BackendClient(async()=>Response.json({version:'v1',data:[{...assistant,model_name:selectedModelName,tools:[selectedTool]}],default_agent_id:assistant.id}));
  client.update({revision:1,startup_id:'classification',base_url:'http://127.0.0.1:8123',state:'ready',can_retry:false,error:null});
  assert.deepEqual((await client.session.listAgents()).data[0].tools,[tool]);
  assert.equal((await client.session.listAgents()).data[0].model_name,'fixture');
  for (const invalidModelName of [null,' ']) {
    selectedModelName=invalidModelName;
    await assert.rejects(client.session.listAgents(),/智能体配置格式无效/);
  }
  selectedModelName='fixture';
  selectedTool={...tool,tags:'搜索'};
  await assert.rejects(client.session.listAgents(),/智能体配置格式无效/);
  client.update(null);
});
