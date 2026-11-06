export interface AgentToolReference {
  catalog:'runtime' | 'tool_library';
  id:string;
  name:string;
}

export interface AgentToolPreview extends AgentToolReference {
  kind:'native' | 'http' | 'python' | 'mcp' | null;
  tags:string[];
  unavailable_reason:string | null;
}

export function isAgentToolPreview(value:unknown):value is AgentToolPreview {
  if (!value || typeof value!=='object') return false;
  const tool=value as Partial<AgentToolPreview>;
  return (tool.catalog==='runtime' || tool.catalog==='tool_library')
    && typeof tool.id==='string' && typeof tool.name==='string'
    && (tool.kind===null || ['native','http','python','mcp'].includes(tool.kind ?? ''))
    && Array.isArray(tool.tags) && tool.tags.every(tag=>typeof tag==='string' && Boolean(tag.trim()))
    && (tool.unavailable_reason===null || typeof tool.unavailable_reason==='string');
}

export interface AgentPreview {
  id:string;
  name:string;
  icon:string | null;
  description:string;
  system_prompt:string | null;
  model_name:string;
  tools:AgentToolPreview[];
  delegation_enabled:boolean;
  is_enabled:boolean;
  is_builtin:boolean;
  is_deleted:boolean;
  model_provider:string;
  approval_tools:string[];
  goal_max_continuations:number;
}

export interface AgentCatalog {data:AgentPreview[]; default_agent_id:string | null;version:string}
export interface ConversationAgent {id:string; name:string; icon:string | null; is_deleted?:boolean}

export interface AgentEdit {name:string;icon:string|null;description:string;system_prompt:string|null;model_name:string|null;is_enabled:boolean}
export interface AgentConfiguration extends Omit<AgentPreview,'model_name'|'tools'|'model_provider'|'approval_tools'|'goal_max_continuations'> {model_name:string|null;tools:AgentToolReference[]}
export interface AgentConfigurationRead {configuration:AgentConfiguration;version:string;global_model_name:string;default_agent_id:string|null}
export interface AgentDetail extends AgentConfigurationRead {data:AgentPreview}
export interface AgentCreate {configuration:AgentEdit;version:string;source_agent_id?:string}
export function editAgent(configuration:AgentConfiguration):AgentEdit {
  const {name,icon,description,system_prompt,model_name,is_enabled}=configuration;
  return {name,icon,description,system_prompt,model_name,is_enabled};
}
