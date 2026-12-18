import type {ToolReference,ToolPreview} from './tool-catalog';

export interface AgentPreview {
  id:string;
  name:string;
  icon:string | null;
  description:string;
  system_prompt:string | null;
  model_name:string;
  tools:ToolPreview[];
  delegation_enabled:boolean;
  auto_compaction_enabled:boolean;
  is_enabled:boolean;
  is_builtin:boolean;
  is_deleted:boolean;
  model_provider:string;
  approval_tools:string[];
}

export interface AgentCatalog {data:AgentPreview[]; default_agent_id:string | null;version:string}
export interface ConversationAgent {id:string; name:string; icon:string | null; is_deleted?:boolean}

export interface AgentConfigurationDraft {name:string;icon:string|null;description:string;system_prompt:string|null;model_name:string|null;is_enabled:boolean;tools:ToolReference[];delegation_enabled:boolean;auto_compaction_enabled:boolean}
export interface AgentConfiguration extends Omit<AgentPreview,'model_name'|'tools'|'model_provider'|'approval_tools'> {model_name:string|null;tools:ToolReference[]}
export interface AgentConfigurationRead {configuration:AgentConfiguration;version:string;global_model_name:string;default_agent_id:string|null}
export interface AgentDetail extends AgentConfigurationRead {data:AgentPreview}
export interface AgentCreate {configuration:AgentConfigurationDraft;version:string;source_agent_id?:string}
export function toAgentConfigurationDraft(configuration:AgentConfiguration):AgentConfigurationDraft {
  const {name,icon,description,system_prompt,model_name,is_enabled,tools,delegation_enabled,auto_compaction_enabled}=configuration;
  return {name,icon,description,system_prompt,model_name,is_enabled,delegation_enabled,auto_compaction_enabled,tools:tools.map(({catalog,id,name})=>({catalog,id,name}))};
}
