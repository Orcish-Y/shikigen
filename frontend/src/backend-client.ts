import type { BackendSnapshot } from "./backend-state";
import { RunProtocolError, validStatus, validateEvent, validateFrame, validateMessage, validateRun } from './run-protocol.ts';
import type { ApprovalResponses } from './approval-decisions.ts';
import type { AnyToolDefinition, ToolDraft, ToolLibraryRead, ToolNameValidation, ToolRead, ToolTest } from './tool-library';
import type {OpenApiPreview, OpenApiSelection} from './openapi-import';
import type { RJSFSchema } from '@rjsf/utils';
import type { McpConnectionDraft, McpConnection, McpTransport, McpObservation, McpDiscovery, McpSelection, McpImportedTool } from './mcp-connections';
import {isToolPreview,type ToolCatalogRead} from './tool-catalog';
import {type AgentCatalog, type AgentConfigurationRead, type AgentCreate, type AgentDetail, type AgentConfigurationDraft} from './agent-management';

export interface Thread {
  id: string;
  user_id: string | null;
  title: string | null;
  created_at: string;
  updated_at: string;
  run_id: string | null;
  run_status: RunStatus | null;
  agent_id?:string | null;
  agent_name?:string | null;
  agent_icon?:string | null;
  agent_is_deleted?:boolean;
}
export interface ThreadPage { data: Thread[]; next_cursor: string | null }
export interface WorkspaceIdentity {workspace_id:string; root:string}
export interface WorkspaceResource {
  workspace_id:string; resource_id:string; absolute_path:string; relative_path:string;
  name:string; kind:'file'; mime_type:string | null; size:number; modified_at:string;
  version:string; can_preview:boolean;
}
export const imageMimeTypes = new Set(['image/png','image/jpeg','image/gif','image/webp','image/bmp','image/svg+xml']);
export type RunStatus = "running" | "completed" | "cancelled" | "interrupted" | "error";
export interface RunUsage {
  total_input:number; total_output:number; total_tokens:number;
  calls?:number;
  by_model?:Record<string, {input:number; output:number; calls:number}>;
}
export interface Run {
  thread_id: string;
  run_id: string;
  status: RunStatus;
  usage?: RunUsage | null;
  usage_pending?: boolean | null;
  error?: string | null;
  error_code?: string | null;
  created_at?: string;
  updated_at?: string;
  completed_at?: string | null;
}
export interface MessageContent {
  type: "human" | "ai" | "tool";
  message_id: string;
  content: string | (string | Record<string, unknown>)[];
  tool_calls?: { id: string; name: string; args: Record<string, unknown> }[];
  tool_call_id?: string;
  name?: string | null;
  status?: "success" | "error";
  artifact?: unknown;
  generation_status?: 'complete' | 'cancelled' | 'error';
}
export interface StoredRunMessage {
  id: number;
  thread_id: string;
  run_id: string;
  run_status?: RunStatus;
  seq: number;
  event_type: string;
  category: "message";
  event_key: string | null;
  content: MessageContent;
  metadata: Record<string, unknown>;
  created_at: string;
}
export interface StoredMessage extends StoredRunMessage { run_status: RunStatus }

function validateStoredMessage(message:StoredRunMessage, threadId:string, sequences:Set<number>) {
  if (!message || message.thread_id !== threadId || typeof message.run_id !== 'string' || !message.run_id.trim()
    || !Number.isSafeInteger(message.id) || message.id < 1 || !Number.isSafeInteger(message.seq)
    || message.seq < 1 || sequences.has(message.seq) || message.category !== 'message'
    || typeof message.event_type !== 'string' || !message.event_type.trim()
    || !(message.event_key === null || typeof message.event_key === 'string')
    || !message.metadata || typeof message.metadata !== 'object' || Array.isArray(message.metadata)
    || typeof message.created_at !== 'string' || !Number.isFinite(Date.parse(message.created_at))
    || Object.hasOwn(message, 'run_status') && !validStatus(message.run_status)) {
    throw new RunProtocolError('消息身份、顺序或公开字段无效', message);
  }
  validateMessage(message.content);
  sequences.add(message.seq);
}

export const runStatusLabels: Record<RunStatus, string> = {
  running: "运行中", interrupted: "等待审批", completed: "已完成",
  cancelled: "已取消", error: "运行失败",
};

function verifiedRun(value: Run, threadId: string, runId?: string): Run {
  validateRun(value, threadId, runId);
  return value;
}

export class BackendRequestError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly retryAfter: string | null;
  constructor(status: number, detail: string, retryAfter: string | null) {
    super(`HTTP ${status}: ${detail}`);
    this.status = status;
    this.detail = detail;
    this.retryAfter = retryAfter;
  }
}
export interface Checkpoint { configurable: { thread_id: string; checkpoint_ns: string; checkpoint_id: string } }
export interface ApprovalRequired {
  status: 'required'; checkpoint: Checkpoint;
  interrupts: { id: string; namespace: string; value: unknown }[];
  graph_signature?:string | null;
}
export type ApprovalPayload = ApprovalRequired
  | { status:'resolved'; checkpoint:Checkpoint; responses:Record<string, {decisions:({type:'approve'} | {type:'reject'; message?:string | null})[]}> }
  | { status:'invalidated'; checkpoint:Checkpoint; interrupt_ids:string[];
      reason:'run_cancelled' | 'configuration_changed' | 'checkpoint_corrupt' };
interface CompactionEstimate { compaction_id:string; tokens_before:number }
export type RunEvent = {seq:number; created_at:string} & (
  | {category:'compaction'; event_type:'started'; payload:CompactionEstimate}
  | {category:'compaction'; event_type:'completed'; payload:CompactionEstimate & {tokens_after:number}}
  | {category:'compaction'; event_type:'unchanged'; payload:CompactionEstimate & {tokens_after:number; reason:string}}
  | {category:'compaction'; event_type:'failed'; payload:CompactionEstimate & {reason:string}}
  | {category:'message'; event_type:'created'; payload:MessageContent}
  | {category:'lifecycle'; event_type:'status_changed'; payload:{status:RunStatus; message?:string | null; error_code?:string | null}}
  | {category:'approval'; event_type:'required' | 'resolved' | 'invalidated'; payload:ApprovalPayload});
export type RunFrame =
  | { event: "metadata"; data: Run }
  | { event: "delta"; data: { seq: number; message_id: string; field: "content" | "reasoning"; value: string } }
  | { event: "event"; data: RunEvent }
  | { event: "error"; data: { code: string; message: string; recoverable: boolean } };

export interface AgentTestIdentity {test_session_id:string; thread_id:string}
export interface AgentTestSendRequest {message:string; draft:AgentConfigurationDraft}
export interface AgentTestApprovalSubmission {checkpoint_id:string; responses:ApprovalResponses}

/** One address lease. Retained callers can never use it after the host revokes it. */
export class BackendSession {
  readonly startupId: string;
  readonly baseUrl: string;
  readonly signal: AbortSignal;
  private fetcher: typeof fetch;
  private pendingTestCleanup:Promise<void>|null=null;

  constructor(startupId: string, baseUrl: string, signal: AbortSignal, fetcher: typeof fetch) {
    this.startupId = startupId;
    this.baseUrl = baseUrl;
    this.signal = signal;
    this.fetcher = fetcher;
  }

  private async request(path: string, init: RequestInit, signal?: AbortSignal) {
    const combined = signal ? AbortSignal.any([this.signal, signal]) : this.signal;
    combined.throwIfAborted();
    const response = await this.fetcher(this.baseUrl + path, { ...init, signal: combined });
    if (combined.aborted) {
      await response.body?.cancel().catch(() => {});
      combined.throwIfAborted();
    }
    if (!response.ok) {
      const detail = await response.text();
      combined.throwIfAborted();
      throw new BackendRequestError(response.status, detail, response.headers.get("Retry-After"));
    }
    return { signal: combined, response };
  }

  private async json<T>(path: string, init: RequestInit = {}, signal?: AbortSignal): Promise<T> {
    const request = await this.request(path, init, signal);
    const data = await request.response.json();
    request.signal.throwIfAborted();
    return data as T;
  }

  async createAgentTest():Promise<AgentTestIdentity> {
    const test=await this.json<AgentTestIdentity>('/api/agent-tests',{method:'POST'});
    if(typeof test?.test_session_id!=='string'||!test.test_session_id||typeof test.thread_id!=='string'||!test.thread_id)throw new RunProtocolError('测试创建结果无效',test);
    return test;
  }
  sendAgentTest(testSessionId:string,threadId:string,request:AgentTestSendRequest,receiveFrame:(frame:RunFrame)=>void,signal?:AbortSignal) {
    return this.sendRun(`/api/agent-tests/${encodeURIComponent(testSessionId)}/stream`,threadId,request,receiveFrame,signal);
  }
  submitAgentTestApproval(testSessionId:string,threadId:string,runId:string,submission:AgentTestApprovalSubmission,receiveFrame:(frame:RunFrame)=>void,signal?:AbortSignal) {
    return this.submitRunApproval(`/api/agent-tests/${encodeURIComponent(testSessionId)}/runs/${encodeURIComponent(runId)}/approval-decisions`,threadId,runId,submission,receiveFrame,signal);
  }
  async cancelAgentTest(testSessionId:string,threadId:string,runId:string):Promise<Run> {
    const {data:run}=await this.json<{data:Run}>(`/api/agent-tests/${encodeURIComponent(testSessionId)}/runs/${encodeURIComponent(runId)}/cancel`,{method:'POST'});
    return verifiedRun(run,threadId,runId);
  }
  async closeAgentTest(testSessionId:string) {
    await this.request(`/api/agent-tests/${encodeURIComponent(testSessionId)}`,{method:'DELETE'});
  }
  closeRemainingAgentTests() {
    this.pendingTestCleanup??=(async()=>{
      await this.request('/api/agent-tests',{method:'DELETE'});
    })().finally(()=>{
      this.pendingTestCleanup=null;
    });
    return this.pendingTestCleanup;
  }

  async getWorkspace(signal?:AbortSignal):Promise<WorkspaceIdentity> {
    const {data:workspace} = await this.json<{data:WorkspaceIdentity}>('/api/workspace', {cache:'no-store'}, signal);
    if (!workspace || typeof workspace.workspace_id !== 'string' || !workspace.workspace_id
      || typeof workspace.root !== 'string' || !workspace.root) throw new Error('工作目录身份无效');
    return workspace;
  }

  getToolManagementSchema(signal?: AbortSignal) {
    return this.json<{data:RJSFSchema}>('/api/tools/schema/http', {cache:'no-store'}, signal);
  }
  async listAgents(signal?:AbortSignal) {
    const catalog=await this.json<AgentCatalog>('/api/agents',{cache:'no-store'},signal);
    if (!catalog || !Array.isArray(catalog.data) || typeof catalog.version!=='string' || !catalog.version || !(catalog.default_agent_id===null || typeof catalog.default_agent_id==='string')) throw new Error('智能体列表格式无效');
    const identities=new Set<string>();
    for (const agent of catalog.data) {
      if (!agent || typeof agent.id!=='string' || !agent.id.trim() || identities.has(agent.id)
        || typeof agent.name!=='string' || !agent.name.trim() || typeof agent.description!=='string'
        || !(agent.icon===null || typeof agent.icon==='string')
        || !(agent.system_prompt===null || typeof agent.system_prompt==='string')
        || typeof agent.model_name!=='string' || !agent.model_name.trim() || typeof agent.model_provider!=='string'
        || typeof agent.is_enabled!=='boolean' || typeof agent.is_builtin!=='boolean' || typeof agent.is_deleted!=='boolean' || typeof agent.delegation_enabled!=='boolean'
        || typeof agent.auto_compaction_enabled!=='boolean'
        || !Array.isArray(agent.tools) || !agent.tools.every(isToolPreview)
        || !Array.isArray(agent.approval_tools) || agent.approval_tools.some(name=>typeof name!=='string')) throw new Error('智能体配置格式无效');
      identities.add(agent.id);
    }
    if (catalog.default_agent_id!==null) {
      const defaultAgent=catalog.data.find(agent=>agent.id===catalog.default_agent_id);
      if(!defaultAgent||defaultAgent.is_deleted)throw new Error('默认智能体不存在或已删除，请检查配置');
      if(!defaultAgent.is_enabled)throw new Error('默认智能体已停用，请检查配置');
    }
    return catalog;
  }
  async setDefaultAgent(agentId:string,version:string):Promise<void> {
    await this.request('/api/agents/default',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({agent_id:agentId,version})});
  }
  async setAgentEnabled(agentId:string,isEnabled:boolean,version:string):Promise<void> {
    await this.request(`/api/agents/${encodeURIComponent(agentId)}`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({is_enabled:isEnabled,version})});
  }
  async deleteAgent(agentId: string, version: string): Promise<void> {
    await this.request(`/api/agents/${encodeURIComponent(agentId)}`, {
      method: 'DELETE', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({version}),
    });
  }
  getAgent(id:string,signal?:AbortSignal) {
    return this.json<AgentDetail>(`/api/agents/${encodeURIComponent(id)}`,{cache:'no-store'},signal);
  }
  saveAgent(id:string,configuration:AgentConfigurationDraft,version:string) {
    return this.json<AgentConfigurationRead>(`/api/agents/${encodeURIComponent(id)}`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({configuration,version})});
  }
  async createAgent(draft:AgentCreate) {
    const result=await this.json<{agent_id:string}>('/api/agents',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(draft)});
    if(typeof result.agent_id!=='string'||!result.agent_id.trim())throw new Error('创建智能体未返回有效身份');
    return result;
  }
  getPythonToolManagementSchema(signal?: AbortSignal) {
    return this.json<{data:RJSFSchema}>('/api/tools/schema/python', {cache:'no-store'}, signal);
  }
  getMcpToolManagementSchema(signal?:AbortSignal) {
    return this.json<{data:RJSFSchema}>('/api/tools/schema/mcp',{cache:'no-store'},signal);
  }
  getMcpConnectionSchema(transport:McpTransport,signal?:AbortSignal) {
    return this.json<{data:RJSFSchema}>(`/api/mcp/schema/${transport}`,{cache:'no-store'},signal);
  }
  listMcpConnections(signal?:AbortSignal) {
    return this.json<ToolRead<McpConnection[]>>('/api/mcp/connections',{cache:'no-store'},signal);
  }
  getMcpConnection(id:string,signal?:AbortSignal) {
    return this.json<ToolRead<McpConnection>>(`/api/mcp/connections/${encodeURIComponent(id)}`,{cache:'no-store'},signal);
  }
  async saveMcpConnection(definition:McpConnectionDraft,saved?:{id:string;version:string}):Promise<string> {
    const init={method:saved ? 'PUT' : 'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(saved ? {definition,version:saved.version} : definition)};
    if (saved) {
      await this.request(`/api/mcp/connections/${encodeURIComponent(saved.id)}`,init);
      return saved.id;
    }
    const {data}=await this.json<{data:{id:string}}>('/api/mcp/connections',init);
    if (!data?.id || typeof data.id !== 'string') throw new Error('创建响应缺少连接 ID');
    return data.id;
  }
  testMcpConnection(id:string) {
    return this.json<{data:McpObservation}>(`/api/mcp/connections/${encodeURIComponent(id)}/test`,{method:'POST'});
  }
  async deleteMcpConnection(id:string,version:string):Promise<void> {
    await this.request(`/api/mcp/connections/${encodeURIComponent(id)}`,{
      method:'DELETE',headers:{'Content-Type':'application/json'},body:JSON.stringify({version}),
    });
  }
  discoverMcpTools(id:string) {
    return this.json<{data:McpDiscovery}>(`/api/mcp/connections/${encodeURIComponent(id)}/discover`,{method:'POST'});
  }
  importMcpTools(id:string,discoveryId:string,tools:McpSelection[]) {
    return this.json<{data:McpImportedTool[]}>(`/api/mcp/connections/${encodeURIComponent(id)}/imports`,{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({discovery_id:discoveryId,tools}),
    });
  }
  async listTools(signal?:AbortSignal) {
    const catalog=await this.json<ToolCatalogRead>('/api/tools',{cache:'no-store'},signal);
    if(!catalog||!Array.isArray(catalog.data)||!catalog.data.every(isToolPreview)||!(catalog.unavailable_reason===null||typeof catalog.unavailable_reason==='string'))throw new Error('工具目录格式无效');
    return catalog;
  }
  listLibraryTools(signal?: AbortSignal) {
    return this.json<ToolLibraryRead>('/api/tools/library', {cache:'no-store'}, signal);
  }
  previewOpenApi(document:string, signal?:AbortSignal) {
    return this.json<ToolRead<OpenApiPreview>>('/api/tools/openapi/preview',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({document}),
    },signal);
  }
  importOpenApiTools(document:string, tools:OpenApiSelection[], version:string) {
    return this.json<{data:{id:string}[]}>('/api/tools/openapi/imports',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({document,tools,version}),
    });
  }
  validateToolName(name: string, toolId?: string, signal?: AbortSignal) {
    const query = new URLSearchParams({name});
    if (toolId) query.set('tool_id', toolId);
    return this.json<{data:ToolNameValidation}>(`/api/tools/validate-name?${query}`, {cache:'no-store'}, signal);
  }
  getTool(id: string, signal?: AbortSignal) {
    return this.json<ToolRead<AnyToolDefinition>>(`/api/tools/${encodeURIComponent(id)}`, {cache:'no-store'}, signal);
  }
  async saveTool(draft: ToolDraft, saved?: {id:string; version:string}):Promise<string> {
    const init = {
      method:saved ? 'PUT' : 'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify(saved ? {definition:draft,version:saved.version} : draft),
    };
    if (saved) {
      await this.request(`/api/tools/${encodeURIComponent(saved.id)}`,init);
      return saved.id;
    }
    const {data} = await this.json<{data:{id:string}}>('/api/tools',init);
    if (!data || typeof data.id !== 'string' || !data.id) throw new Error('创建响应缺少工具 ID');
    return data.id;
  }
  startToolTest(id: string, inputs: Record<string, unknown>, signal?:AbortSignal) {
    return this.json<{data:ToolTest}>(`/api/tools/${encodeURIComponent(id)}/tests`, {
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({inputs}),
    },signal);
  }
  startToolDraftTest(definition:ToolDraft, inputs:Record<string,unknown>, toolId?:string, signal?:AbortSignal) {
    return this.json<{data:ToolTest}>('/api/tools/tests', {
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({definition,inputs,tool_id:toolId}),
    },signal);
  }
  async deleteTool(id:string, version:string):Promise<void> {
    await this.request(`/api/tools/${encodeURIComponent(id)}`, {
      method:'DELETE',headers:{'Content-Type':'application/json'},body:JSON.stringify({version}),
    });
  }
  getToolTest(id: string, signal?: AbortSignal) {
    return this.json<{data:ToolTest}>(`/api/tools/tests/${encodeURIComponent(id)}`, {cache:'no-store'}, signal);
  }
  cancelToolTest(id:string, signal?:AbortSignal) {
    return this.json<{data:ToolTest}>(`/api/tools/tests/${encodeURIComponent(id)}/cancel`, {method:'POST'}, signal);
  }

  async resolveResource(reference:string, signal?:AbortSignal):Promise<WorkspaceResource> {
    const query = new URLSearchParams({path:reference});
    const {data:resource} = await this.json<{data:WorkspaceResource}>(`/api/workspace/resources/resolve?${query}`, {cache:'no-store'}, signal);
    if (!resource || ['workspace_id','resource_id','absolute_path','relative_path','name','version'].some(field =>
      typeof resource[field as keyof WorkspaceResource] !== 'string' || !resource[field as keyof WorkspaceResource])
      || resource.kind !== 'file' || !Number.isSafeInteger(resource.size) || resource.size < 0
      || typeof resource.modified_at !== 'string' || !Number.isFinite(Date.parse(resource.modified_at))
      || typeof resource.can_preview !== 'boolean' || !(resource.mime_type === null || typeof resource.mime_type === 'string')) {
      throw new Error('资源身份或文件元数据无效');
    }
    return resource;
  }

  async readResourceImage(resourceId:string, signal?:AbortSignal):Promise<Blob> {
    const request = await this.request(`/api/workspace/resources/${encodeURIComponent(resourceId)}/image`, {cache:'no-store'}, signal);
    const mime = request.response.headers.get('content-type')?.split(';')[0].trim().toLowerCase();
    if (!mime || !imageMimeTypes.has(mime)) {
      await request.response.body?.cancel().catch(() => {});
      throw new Error('图片响应格式不支持');
    }
    const blob = await request.response.blob();
    request.signal.throwIfAborted();
    if (blob.size > 20 * 1024 * 1024) throw new Error('图片超过 20MiB，无法自动预览');
    return blob;
  }

  async threads(limit: number, signal?: AbortSignal, cursor?: string | null): Promise<ThreadPage> {
    if (!Number.isSafeInteger(limit) || limit <= 0) throw new Error("每页会话条数必须是正整数");
    const params = new URLSearchParams({ limit: String(limit) });
    if (cursor != null) params.set("cursor", cursor);
    const page = await this.json<ThreadPage>(
      `/api/threads?${params}`,
      { cache: "no-store" }, signal);
    if (!page || !Array.isArray(page.data) || page.data.length > limit
        || (page.next_cursor !== null && (typeof page.next_cursor !== "string" || !page.next_cursor))) {
      throw new Error("会话分页格式无效");
    }
    for (const thread of page.data) this.validateThread(thread);
    return page;
  }

  private validateThread(thread: Thread) {
    if (!thread || typeof thread.id !== "string" || !thread.id.trim()
        || (thread.title !== null && typeof thread.title !== "string")
        || (thread.user_id !== null && typeof thread.user_id !== "string")
        || typeof thread.created_at !== "string" || !Number.isFinite(Date.parse(thread.created_at))
        || typeof thread.updated_at !== "string" || !Number.isFinite(Date.parse(thread.updated_at))
        || !(thread.run_id === null && thread.run_status === null
          || typeof thread.run_id === "string" && thread.run_id.trim() && validStatus(thread.run_status))) {
      throw new Error("会话摘要字段或运行状态无效");
    }
  }

  async getThread(threadId: string, signal?: AbortSignal): Promise<Thread> {
    const {data: thread} = await this.json<{data:Thread}>(
      `/api/threads/${encodeURIComponent(threadId)}`, {cache:'no-store'}, signal,
    );
    this.validateThread(thread);
    if(thread.id!==threadId)throw new Error('会话详情返回了不同的会话身份');
    return thread;
  }

  async createThread(agentId?:string) {
    const result = await this.json<{thread_id:string}>("/api/threads", { method: "POST", ...(agentId?{headers:{'Content-Type':'application/json'},body:JSON.stringify({agent_id:agentId})}:{}) });
    if (typeof result.thread_id !== "string" || !result.thread_id.trim()) throw new Error("新建会话未返回有效身份");
    return result;
  }

  async messages(threadId: string, signal?: AbortSignal) {
    const { data } = await this.json<{ data: StoredMessage[] }>(
      `/api/threads/${encodeURIComponent(threadId)}/messages`, { cache: "no-store" }, signal);
    if (!Array.isArray(data)) throw new RunProtocolError("会话历史格式无效", data);
    const statuses = new Map<string, RunStatus>();
    const sequences = new Set<number>();
    for (const message of data) {
      validateStoredMessage(message, threadId, sequences);
      if (!validStatus(message.run_status) || (statuses.has(message.run_id) && statuses.get(message.run_id) !== message.run_status)) {
        throw new RunProtocolError("消息所属运行状态无效或不一致", message);
      }
      statuses.set(message.run_id, message.run_status);
    }
    return data.sort((a, b) => a.seq - b.seq);
  }

  async runMessages(threadId: string, runId: string, signal?: AbortSignal): Promise<StoredRunMessage[]> {
    const {data} = await this.json<{data:StoredRunMessage[]}>(
      `/api/threads/${encodeURIComponent(threadId)}/runs/${encodeURIComponent(runId)}/messages`, {cache:'no-store'}, signal);
    if (!Array.isArray(data)) throw new RunProtocolError('运行消息格式无效', data);
    const sequences = new Set<number>();
    for (const message of data) {
      validateStoredMessage(message, threadId, sequences);
      if (message.run_id !== runId) throw new RunProtocolError('消息不属于当前运行', message);
    }
    return data.sort((a,b) => a.seq-b.seq);
  }

  async cancel(threadId:string, runId:string, signal?:AbortSignal):Promise<Run> {
    const {data} = await this.json<{data:Omit<Run,'run_id'> & {id:string}}>(
      `/api/threads/${encodeURIComponent(threadId)}/runs/${encodeURIComponent(runId)}/cancel`, {method:'POST'}, signal);
    if (!data || typeof data !== 'object') throw new RunProtocolError('取消快照无效', data);
    const {id, ...fields} = data;
    const run = verifiedRun({...fields, run_id:id}, threadId, runId);
    if (!['completed','cancelled','error'].includes(run.status)) throw new RunProtocolError('取消响应不是终态，结果待核实', data);
    return run;
  }

  async runSnapshot(threadId: string, runId: string, signal?: AbortSignal): Promise<Run> {
    const { data } = await this.json<{ data: Omit<Run, "run_id"> & { id: string } }>(
      `/api/threads/${encodeURIComponent(threadId)}/runs/${encodeURIComponent(runId)}`, { cache: "no-store" }, signal);
    if (!data || typeof data !== 'object') throw new RunProtocolError('运行快照无效', data);
    const { id, ...fields } = data;
    return verifiedRun({ ...fields, run_id: id }, threadId, runId);
  }

  async getRunEvents(threadId:string, runId:string, signal?:AbortSignal):Promise<RunEvent[]> {
    const request = await this.request(
      `/api/threads/${encodeURIComponent(threadId)}/runs/${encodeURIComponent(runId)}/events`, {cache:'no-store'}, signal).catch(error=>{
        if(error instanceof BackendRequestError && error.status===500) {
          let diagnostic;
          try { diagnostic=JSON.parse(error.detail)?.detail; } catch { /* Keep ordinary HTTP failures unchanged. */ }
          if(diagnostic?.code==='invalid_run_event' && Object.hasOwn(diagnostic,'raw_event')) {
            throw new RunProtocolError('已存运行事件与公开协议不兼容',diagnostic.raw_event);
          }
        }
        throw error;
      });
    const rawHistory=await request.response.text();
    request.signal.throwIfAborted();
    let response:unknown;
    try { response=JSON.parse(rawHistory); }
    catch { throw new RunProtocolError('运行事件历史 JSON 无法解析',rawHistory); }
    const events=response && typeof response==='object' ? (response as {data?:unknown}).data : undefined;
    if (!Array.isArray(events)) throw new RunProtocolError('运行事件历史格式无效',response);
    // Validate the complete response before it can enter the shared fact projection.
    for (const event of events) validateEvent(event,threadId);
    return events.sort((left,right)=>left.seq-right.seq);
  }

  send(threadId: string, message: string, receiveFrame: (frame: RunFrame) => void, signal?: AbortSignal) {
    return this.sendRun(`/api/threads/${encodeURIComponent(threadId)}/stream`,threadId,{message},receiveFrame,signal);
  }

  private sendRun(path:string,threadId:string,submission:{message:string},receiveFrame:(frame:RunFrame)=>void,signal?:AbortSignal) {
    return this.stream(path, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(submission),
    }, this.createRunFrameReceiver(threadId, receiveFrame), signal);
  }

  observe(threadId: string, runId: string, receiveFrame: (frame: RunFrame) => void, signal?: AbortSignal) {
    return this.stream(`/api/threads/${encodeURIComponent(threadId)}/runs/${encodeURIComponent(runId)}/stream`, {}, this.createRunFrameReceiver(threadId, receiveFrame, runId), signal);
  }

  submitApproval(threadId:string, runId:string, responses:ApprovalResponses, receiveFrame:(frame:RunFrame) => void, signal?:AbortSignal) {
    return this.submitRunApproval(`/api/threads/${encodeURIComponent(threadId)}/runs/${encodeURIComponent(runId)}/approval-decisions`,threadId,runId,{responses},receiveFrame,signal);
  }

  private submitRunApproval(path:string, threadId:string, runId:string, submission:{responses:ApprovalResponses}, receiveFrame:(frame:RunFrame) => void, signal?:AbortSignal) {
    return this.stream(path, {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(submission),
    }, this.createRunFrameReceiver(threadId, receiveFrame, runId), signal);
  }

  private createRunFrameReceiver(threadId: string, receiveFrame: (frame: RunFrame) => void, runId?: string) {
    let metadata = false;
    return (frame: RunFrame) => {
      frame = validateFrame(frame.event, frame.data, threadId, runId);
      if (frame.event === "metadata") {
        runId = frame.data.run_id;
        metadata = true;
      }
      if (!metadata && frame.event !== 'metadata' && frame.event !== 'error') throw new RunProtocolError('事件流缺少有效运行身份', frame.data);
      receiveFrame(frame);
    };
  }

  private async stream(path: string, init: RequestInit, receiveFrame: (frame: RunFrame) => void, signal?: AbortSignal) {
    const request = await this.request(path, init, signal);
    const response = request.response;
    if (!response.body || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
      await response.body?.cancel().catch(() => {});
      throw new RunProtocolError("后端未返回事件流", response.headers.get('content-type'));
    }
    const reader = response.body.getReader();
    const cancel = () => { void reader.cancel().catch(() => {}); };
    request.signal.addEventListener("abort", cancel, { once: true });
    const decoder = new TextDecoder();
    let buffer = "", event = "", data: string[] = [];
    try {
      while (true) {
        const chunk = await reader.read();
        request.signal.throwIfAborted();
        if (chunk.done) break;
        buffer += decoder.decode(chunk.value, { stream: true });
        let newline: number;
        while ((newline = buffer.indexOf("\n")) !== -1) {
          const line = buffer.slice(0, newline).replace(/\r$/, "");
          buffer = buffer.slice(newline + 1);
          if (!line) {
            request.signal.throwIfAborted();
            if (data.length && ["metadata", "delta", "event", "error"].includes(event)) {
              const raw = data.join('\n');
              let payload: unknown;
              try { payload = JSON.parse(raw); } catch { throw new RunProtocolError('SSE JSON 无法解析', raw); }
              receiveFrame({ event, data: payload } as RunFrame);
            }
            event = "";
            data = [];
          } else if (line.startsWith("event:")) event = line.slice(6).replace(/^ /, "");
          else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
        }
      }
      if (buffer.trim() || data.length) throw new RunProtocolError('SSE 在完整帧结束前断开', buffer || data.join('\n'));
    } finally {
      request.signal.removeEventListener("abort", cancel);
      await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  }
}

/** Updated synchronously by the ordered host subscription, before React renders. */
export class BackendClient {
  session: BackendSession | null = null;
  private controller: AbortController | null = null;
  private fetcher: typeof fetch;

  constructor(fetcher: typeof fetch = globalThis.fetch.bind(globalThis)) { this.fetcher = fetcher; }

  update(snapshot: BackendSnapshot | null) {
    const ready = snapshot?.state === "ready" && snapshot.startup_id && snapshot.base_url;
    if (ready && this.session?.startupId === snapshot.startup_id && this.session.baseUrl === snapshot.base_url) return;
    this.controller?.abort();
    this.controller = null;
    this.session = null;
    if (ready) {
      this.controller = new AbortController();
      this.session = new BackendSession(snapshot.startup_id!, snapshot.base_url!, this.controller.signal, this.fetcher);
    }
  }
}
