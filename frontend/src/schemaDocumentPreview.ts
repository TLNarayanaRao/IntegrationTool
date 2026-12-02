const maxFormatLength = 256 * 1024;
const maxDepth = 100;
const xmlNamespace = 'http://www.w3.org/XML/1998/namespace';
const parserErrorNamespaces = ['http://www.mozilla.org/newlayout/xml/parsererror.xml', 'http://www.w3.org/1999/xhtml'];
const jsonToken = /"(?:[^"\\]|\\[\s\S])*"|[^\s{}[\],:"]+|[{}[\],:]/g;

export function parseSchemaDocumentXml(source: string): Document {
  const markup = /<!--[\s\S]*?-->|<!\[CDATA\[[\s\S]*?\]\]>|<\?[\s\S]*?\?>|<!\s*(DOCTYPE|ENTITY)\b/gi;
  for (const match of source.matchAll(markup)) {
    if (match[1]) throw new Error('XML must be free of DTDs and entity declarations.');
  }
  const document = new DOMParser().parseFromString(source, 'application/xml');
  if (!document.documentElement || parserErrorNamespaces.some(namespace => document.getElementsByTagNameNS(namespace, 'parsererror').length)) {
    throw new Error('Enter well-formed XML.');
  }
  return document;
}

// Format the tokens instead of reserializing the parsed value. This keeps
// duplicate keys, numeric precision, key order and string escapes intact.
function formatJson(source: string): string {
  JSON.parse(source);
  const tokens = source.match(jsonToken) ?? [];
  const output: string[] = [];
  let depth = 0;
  const indent = () => '\n' + '  '.repeat(depth);
  for (let index = 0; index < tokens.length; index++) {
    const token = tokens[index];
    if (token === '{' || token === '[') {
      const closing = token === '{' ? '}' : ']';
      if (tokens[index + 1] === closing) {
        output.push(token + closing);
        index++;
        continue;
      }
      if (++depth > maxDepth) throw new RangeError();
      output.push(token, indent());
    } else if (token === '}' || token === ']') {
      depth--;
      output.push(indent(), token);
    } else if (token === ',') {
      output.push(token, indent());
    } else {
      output.push(token === ':' ? ': ' : token);
    }
  }
  return output.join('');
}

type Syntax = 'key' | 'string' | 'number' | 'literal' | 'tag' | 'attribute' | 'comment' | 'meta';
type Token = { text: string; syntax?: Syntax };
export type PreviewBranch = { id: number; label: string; start: Token[]; end: Token[]; children: PreviewPart[] };
export type PreviewPart = Token | PreviewBranch;

function xmlTagTokens(text: string, tag: string): Token[] {
  const start = text.indexOf(tag) + tag.length;
  const tail = text.slice(start);
  const tokens: Token[] = [{ text: text.slice(0, start), syntax: 'tag' }];
  let offset = 0;
  for (const match of tail.matchAll(/"[^"]*"|'[^']*'|[^\s="']+(?=\s*=)/g)) {
    if (match.index > offset) tokens.push({ text: tail.slice(offset, match.index) });
    tokens.push({ text: match[0], syntax: /^["']/.test(match[0]) ? 'string' : 'attribute' });
    offset = match.index + match[0].length;
  }
  if (offset < tail.length) tokens.push({ text: tail.slice(offset), syntax: 'tag' });
  return tokens;
}

/** Build folding ranges from formatted text so lexical values and XML mixed content stay intact. */
export function schemaPreviewParts(text: string, xml: boolean): { parts: PreviewPart[]; branchCount: number } | undefined {
  const pattern = xml ? /<!--[\s\S]*?-->|<!\[CDATA\[[\s\S]*?\]\]>|<\?[\s\S]*?\?>|<[^<>"']*(?:"[^"]*"[^<>"']*|'[^']*'[^<>"']*)*>|[^<]+/g : jsonToken;
  const parts: PreviewPart[] = [];
  const stack: PreviewBranch[] = [];
  let branchCount = 0, tokenCount = 0, offset = 0, jsonKey = '';
  const append = (...tokens: PreviewPart[]) => (stack[stack.length - 1]?.children ?? parts).push(...tokens);
  for (const match of text.matchAll(pattern)) {
    if (++tokenCount > 8_000 || stack.length > maxDepth) return undefined;
    if (match.index > offset) append({ text: text.slice(offset, match.index) });
    const value = match[0];
    offset = match.index + value.length;
    let opening = '', closing = false;
    let tokens: Token[];
    if (xml) {
      if (value.startsWith('<!--')) tokens = [{ text: value, syntax: 'comment' }];
      else if (value.startsWith('<?') || value.startsWith('<![')) tokens = [{ text: value, syntax: 'meta' }];
      else {
        const tag = value.match(/^<\/?([^\s/>]+)/)?.[1];
        tokens = tag ? xmlTagTokens(value, tag) : [{ text: value }];
        if (tag && value.startsWith('</')) closing = true;
        else if (tag && !value.endsWith('/>')) opening = `<${tag}>`;
      }
    } else {
      if (value === '{' || value === '[') opening = `${jsonKey ? `${jsonKey} ` : ''}${value === '{' ? 'object' : 'array'}`;
      closing = value === '}' || value === ']';
      const key = value.startsWith('"') && /^\s*:/.test(text.slice(offset));
      const syntax = key ? 'key' : value.startsWith('"') ? 'string' : /^[-0-9]/.test(value) ? 'number'
        : /^(true|false|null)$/.test(value) ? 'literal' : undefined;
      tokens = [{ text: value, syntax }];
      if (key) jsonKey = value;
      else if (value !== ':') jsonKey = '';
    }
    tokenCount += tokens.length - 1;
    if (tokenCount > 8_000) return undefined;
    if (opening) {
      const branch: PreviewBranch = { id: match.index, label: opening, start: tokens, end: [], children: [] };
      append(branch);
      stack.push(branch);
    } else if (closing) {
      const branch = stack.pop();
      if (!branch) return undefined;
      branch.end = tokens;
      if (branch.children.length) branchCount++;
    } else {
      append(...tokens);
    }
  }
  if (stack.length) return undefined;
  if (offset < text.length) append({ text: text.slice(offset) });
  return { parts, branchCount };
}

function formatXml(source: string): string {
  const document = parseSchemaDocumentXml(source);
  const serializer = new XMLSerializer();
  const declaration = source.match(/^\uFEFF?<\?xml\s[\s\S]*?\?>/)?.[0].replace(/^\uFEFF/, '');

  function indentElement(element: Element, depth: number, preserveSpace: boolean) {
    if (depth > maxDepth) throw new RangeError();
    const space = element.getAttributeNS(xmlNamespace, 'space');
    const preserve = space === 'preserve' || (space !== 'default' && preserveSpace);
    const children = Array.from(element.childNodes);
    const elements = children.filter((child): child is Element => child.nodeType === 1);
    // Keep mixed content and inline spacing together in the preview.
    if (!elements.length || preserve || children.some(child => {
      const text = child.nodeValue ?? '';
      return child.nodeType === 4 || (child.nodeType === 3 && /[^\t\r\n ]|^[\t ]+$/.test(text));
    })) return;

    for (const child of children) {
      if (child.nodeType === 3) element.removeChild(child);
      else element.insertBefore(document.createTextNode('\n' + '  '.repeat(depth + 1)), child);
    }
    for (const child of elements) indentElement(child, depth + 1, preserve);
    element.appendChild(document.createTextNode('\n' + '  '.repeat(depth)));
  }

  indentElement(document.documentElement, 0, false);
  const parts = declaration ? [declaration] : [];
  for (const node of Array.from(document.childNodes)) {
    // The XML declaration is exposed as a processing instruction by some DOM implementations.
    if (node.nodeType !== 3 && !(node.nodeType === 7 && node.nodeName === 'xml')) {
      parts.push(serializer.serializeToString(node));
    }
  }
  return parts.join('\n');
}

export function schemaDocumentPreview(source: string, xml: boolean): { text: string; notice?: string } {
  if (!source.trim()) return { text: source, notice: 'This file is empty.' };
  if (source.length > maxFormatLength) return { text: source, notice: 'Showing original text for this large file.' };
  try {
    return { text: xml ? formatXml(source) : formatJson(source) };
  } catch (error) {
    return { text: source, notice: error instanceof RangeError ? 'Showing original text for this deeply nested file.' :
      `Showing original text. Check the ${xml ? 'XML' : 'JSON'} syntax in Source.` };
  }
}
