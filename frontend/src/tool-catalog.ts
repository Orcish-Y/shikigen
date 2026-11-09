export interface ToolReference {
  catalog:'runtime' | 'tool_library';
  id:string;
  name:string;
}

export function hasSameToolIdentity(left:ToolReference,right:ToolReference):boolean {
  return left.catalog===right.catalog&&left.id===right.id;
}

export interface ToolPreview extends ToolReference {
  display_name?:string|null;
  description?:string;
  connection_id?:string|null;
  remote_name?:string|null;
  kind:'native' | 'http' | 'python' | 'mcp' | null;
  tags:string[];
  unavailable_reason:string | null;
}

export function isToolPreview(value:unknown):value is ToolPreview {
  if (!value || typeof value!=='object') return false;
  const tool=value as Partial<ToolPreview>;
  return (tool.catalog==='runtime' || tool.catalog==='tool_library')
    && typeof tool.id==='string' && typeof tool.name==='string'
    && (tool.display_name===undefined||tool.display_name===null||typeof tool.display_name==='string')
    && (tool.description===undefined||typeof tool.description==='string')
    && (tool.connection_id===undefined||tool.connection_id===null||typeof tool.connection_id==='string')
    && (tool.remote_name===undefined||tool.remote_name===null||typeof tool.remote_name==='string')
    && (tool.kind===null || ['native','http','python','mcp'].includes(tool.kind ?? ''))
    && Array.isArray(tool.tags) && tool.tags.every(tag=>typeof tag==='string' && Boolean(tag.trim()))
    && (tool.unavailable_reason===null || typeof tool.unavailable_reason==='string');
}

export interface ToolCatalogRead {data:ToolPreview[];unavailable_reason:string|null}
