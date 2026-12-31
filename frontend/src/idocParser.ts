// The SAP IDoc Parser decodes documents locally, so it needs an IDoc definition
// but no SAP connection. The definition is the XSD selected from Schemas or,
// without one, what the task's IDoc Listener (its connection) fetched.
// backend/app/sap.py idoc_parser_config follows the same order.
type Node = { id?: string; name?: string; type?: string; config?: any };
type Connection = { id: string; name?: string; type: string; config?: any };

export const isIdocParser = (node?: Node | null) => node?.type === "sap" && node.config?.operation === "idoc_parser";

/** SAP's own IDoc library is loaded from the driver folder of a connection; the built-in parser needs none. */
export const usesJidocLibrary = (config?: any) => /^sap jidoc/i.test(String(config?.parserEngine || "").trim());

export type IdocDefinition = { idocType: string; definition?: any; from: string };

const fetched = (config: any, idocType?: string) => idocType
  ? [...(config?.idocCatalog || []), config?.selectedIdoc].find((item: any) => item?.idocType === idocType)
  : config?.selectedIdoc;

/** The definition an IDoc Parser uses while no XSD is selected; undefined when it has none. */
export function inheritedIdocDefinition(parser: Node, activities: Node[] = [], resources: Connection[] = []): IdocDefinition | undefined {
  const connections = resources.filter(item => item.type === "sap");
  const own = connections.find(item => item.id === parser.config?.resourceId);
  let idocType = String(parser.config?.idocType || "");
  if (own) {
    const definition = fetched({ ...own.config, ...parser.config }, idocType || own.config?.idocType);
    const type = idocType || own.config?.idocType || definition?.idocType;
    if (definition || type) return { idocType: type, definition, from: own.name || own.id };
  }
  for (const listener of activities.filter(item => item.type === "sap" && item.config?.operation === "idoc_listener")) {
    const config = { ...connections.find(item => item.id === listener.config?.resourceId)?.config, ...listener.config };
    const definition = fetched(config, idocType || listener.config?.idocType);
    if (definition) return { idocType: idocType || definition.idocType, definition, from: listener.name || "IDoc Listener" };
    if (!idocType && config.idocType) idocType = String(config.idocType);
  }
  if (!idocType) return undefined;
  const connection = connections.find(item => fetched(item.config, idocType));
  return { idocType, definition: connection && fetched(connection.config, idocType), from: connection?.name || "" };
}
