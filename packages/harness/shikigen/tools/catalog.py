"""合并内置工具和工具库的展示目录，不装配或执行工具。"""

from shikigen.contracts.tool_catalog import ToolCatalogRead, ToolPreview
from shikigen.core.tool_registry import ToolRegistry
from shikigen.tools.tool_library import ToolLibrary, ToolLibraryError


class ToolCatalog:
  def __init__(self, registry: ToolRegistry, library: ToolLibrary):
    self._registry = registry
    self._library = library

  async def list_tools(self) -> ToolCatalogRead:
    tools = []
    for name, tool in self._registry.tools.items():
      classification = self._registry.get_classification(name)
      if classification.kind == "native":
        tools.append(
          ToolPreview(
            catalog="runtime",
            id=name,
            name=tool.name,
            display_name=tool.name,
            description=tool.description,
            kind=classification.kind,
            tags=classification.tags,
          )
        )
    try:
      definitions, _ = await self._library.list_tools_with_availability()
    except ToolLibraryError:
      return ToolCatalogRead(data=tools, unavailable_reason="工具库暂不可读，请重试")
    tools.extend(
      ToolPreview(
        catalog="tool_library",
        id=definition.id,
        name=definition.name,
        display_name=definition.display_name,
        description=definition.description,
        kind=definition.kind,
        tags=definition.tags,
        unavailable_reason=reason,
        connection_id=definition.connection_id if definition.kind == "mcp" else None,
        remote_name=definition.remote_name if definition.kind == "mcp" else None,
      )
      for definition, reason in definitions
    )
    return ToolCatalogRead(data=tools)
