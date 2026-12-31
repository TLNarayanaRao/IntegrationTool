// Draws the documentation's diagrams as plain SVG: no scripts, no links, no
// outside files. `grid` draws boxes, zones and connections; `sequence` draws
// messages between participants over time. `problems` lists layout mistakes
// (a line through a box, text over text), so tests can reject them.
const WIDTH = 940;
const MARGIN = 22;
const FONT = "'Segoe UI', Arial, Helvetica, sans-serif";
const INK = '#17293b', MUTED = '#4b6075', PAPER = '#fbfdff';

export const tones = {
 people: ['#eef1f6', '#5b6f86'], studio: ['#e3effc', '#1c66ad'], runtime: ['#dff4f1', '#0b7a70'],
 control: ['#ece6fb', '#6540b5'], agent: ['#f3e7f8', '#8a3ba3'], data: ['#fdf1d9', '#a66a00'],
 external: ['#f0f2f4', '#66727e'], security: ['#fde6e6', '#b23434'], build: ['#e5f5e2', '#357a29'],
};
const tone = name => { if (!tones[name]) throw new Error(`Unknown diagram tone: ${name}`); return tones[name]; };

const xml = value => String(value).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const round = value => Math.round(value * 10) / 10;
const charWidth = c => /[ijl.,:;|!'`]/.test(c) ? .27 : /[ftr()\[\] /\\-]/.test(c) ? .36 : /[mwMW@%]/.test(c) ? .9 : /[A-Z&]/.test(c) ? .68 : .56;
/** Estimated width in pixels; slightly generous so text never leaves its box. */
export const textWidth = (text, size, bold = false) => [...String(text)].reduce((sum, c) => sum + charWidth(c), 0) * size * (bold ? 1.07 : 1);

export function wrap(text, width, size, bold = false) {
 const lines = [];
 let line = '';
 for (const word of String(text).split(/\s+/).filter(Boolean)) {
  const next = line ? `${line} ${word}` : word;
  if (line && textWidth(next, size, bold) > width) { lines.push(line); line = word; } else line = next;
 }
 if (line) lines.push(line);
 return lines;
}

const label = (lines, x, y, size, { fill = INK, bold = false, anchor = 'middle', gap = size * 1.3 } = {}) => lines.map((line, i) =>
 `<text x="${round(x)}" y="${round(y + i * gap)}" font-size="${size}" fill="${fill}" text-anchor="${anchor}"${bold ? ' font-weight="600"' : ''}>${xml(line)}</text>`).join('');

const overlap = (a, b, slack = 0) => a.x + a.w > b.x + slack && b.x + b.w > a.x + slack && a.y + a.h > b.y + slack && b.y + b.h > a.y + slack;

function page(diagram, height, body) {
 return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${WIDTH} ${Math.ceil(height)}" width="${WIDTH}" height="${Math.ceil(height)}" role="img" font-family="${FONT}">`
  + `<title>${xml(diagram.title)}</title><desc>${xml(diagram.alt)}</desc>`
  + `<rect width="100%" height="100%" rx="12" fill="${PAPER}" stroke="#cfdae6"/>${body}</svg>\n`;
}
const HEAD = 46;
const heading = title => label([title], MARGIN, 30, 17, { bold: true, anchor: 'start' });

const arrowHead = (x, y, side, color) => {
 const d = { left: [-9, -4.5, -9, 4.5], right: [9, -4.5, 9, 4.5], top: [-4.5, -9, 4.5, -9], bottom: [-4.5, 9, 4.5, 9] }[side];
 return `<path d="M${round(x)} ${round(y)}l${d[0]} ${d[1]}L${round(x + d[2])} ${round(y + d[3])}z" fill="${color}"/>`;
};

const TITLE = 13, LINE = 11.5, PAD = 10;
function measure(box, w) {
 const title = wrap(box.title, w - 2 * PAD, TITLE, true);
 const lines = (box.lines || []).flatMap(line => wrap(line, w - 2 * PAD, LINE));
 return { title, lines, h: 2 * PAD + title.length * 17 + (lines.length ? 3 + lines.length * 15 : 0) };
}

/**
 * spec: { id, title, alt, cols, rowGap?, colGap?,
 *  boxes: [{ id, at: [column, row], span?, title, lines?, tone }],
 *  zones?: [{ label, tone, of: [box ids], pad? }],
 *  edges?: [[from, to, text?, { dash?, both?, sides?: [from, to], leg?: 'source'|'target', shift?, at? }]] }
 */
export function grid(spec) {
 const problems = [];
 const { cols, colGap = 34, rowGap = 50 } = spec;
 const zonePad = Math.max(0, ...(spec.zones || []).map(zone => zone.pad ?? 12));
 const left = MARGIN + zonePad;
 const cell = (WIDTH - 2 * left - colGap * (cols - 1)) / cols;
 const boxes = new Map();
 const rows = [];
 for (const item of spec.boxes) {
  const [column, row] = item.at, span = item.span || 1;
  if (column + span > cols) throw new Error(`${spec.id}: ${item.id} leaves the grid`);
  const w = cell * span + colGap * (span - 1);
  const size = measure(item, w);
  boxes.set(item.id, { ...item, ...size, x: left + column * (cell + colGap), w });
  rows[row] = Math.max(rows[row] || 0, size.h);
  for (const word of [...size.title.map(t => [t, TITLE, true]), ...size.lines.map(t => [t, LINE, false])])
   if (textWidth(...word) > w - PAD) problems.push(`${spec.id}: text is wider than box ${item.id}: ${word[0]}`);
 }
 const gapOf = row => Array.isArray(rowGap) ? rowGap[row] ?? 50 : rowGap;
 const tops = [];
 let y = HEAD + (spec.zones?.length ? 18 + zonePad : 8);
 for (let row = 0; row < rows.length; row++) { tops[row] = y; y += (rows[row] || 0) + gapOf(row); }
 let height = y - gapOf(rows.length - 1) + (spec.zones?.length ? zonePad : 0) + MARGIN;
 for (const box of boxes.values()) { box.y = tops[box.at[1]]; box.h = rows[box.at[1]]; }
 const get = id => { const box = boxes.get(id); if (!box) throw new Error(`${spec.id}: no box ${id}`); return box; };

 const zones = (spec.zones || []).map(zone => {
  const members = zone.of.map(get), pad = zone.pad ?? 12;
  const x = Math.min(...members.map(b => b.x)) - pad, top = Math.min(...members.map(b => b.y)) - pad - 18;
  return { ...zone, x, y: top, w: Math.max(...members.map(b => b.x + b.w)) + pad - x, h: Math.max(...members.map(b => b.y + b.h)) + pad - top };
 });
 for (const zone of zones) for (const box of boxes.values())
  if (!zone.of.includes(box.id) && overlap(zone, box)) problems.push(`${spec.id}: zone "${zone.label}" covers box ${box.id}`);

 // Choose the sides first, then spread the connections that share a side.
 const edges = (spec.edges || []).map(([from, to, text = '', options = {}]) => {
  const a = get(from), b = get(to);
  const across = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x), down = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
  let sides = options.sides;
  if (!sides) sides = down > 0 ? (a.x < b.x ? ['right', 'left'] : ['left', 'right']) : a.y < b.y ? ['bottom', 'top'] : ['top', 'bottom'];
  const vertical = ['top', 'bottom'].includes(sides[0]) && ['top', 'bottom'].includes(sides[1]);
  const horizontal = !['top', 'bottom'].includes(sides[0]) && !['top', 'bottom'].includes(sides[1]);
  const straight = !options.sides && (vertical ? across > 30 : horizontal && down > 0);
  return { a, b, text, options, sides, vertical, horizontal, straight };
 });
 const ports = new Map();
 for (const edge of edges) {
  if (edge.straight) {
   const lo = edge.vertical ? Math.max(edge.a.x, edge.b.x) : Math.max(edge.a.y, edge.b.y);
   const hi = edge.vertical ? Math.min(edge.a.x + edge.a.w, edge.b.x + edge.b.w) : Math.min(edge.a.y + edge.a.h, edge.b.y + edge.b.h);
   edge.p = edge.q = (lo + hi) / 2 + (edge.options.shift || 0);
   continue;
  }
  for (const [end, box, other] of [['p', edge.a, edge.b], ['q', edge.b, edge.a]]) {
   const side = edge.sides[end === 'p' ? 0 : 1], key = `${box.id} ${side}`;
   if (!ports.has(key)) ports.set(key, []);
   ports.get(key).push({ edge, end, box, side, order: ['top', 'bottom'].includes(side) ? other.x + other.w / 2 : other.y + other.h / 2 });
  }
 }
 for (const list of ports.values()) {
  list.sort((m, n) => m.order - n.order);
  list.forEach(({ edge, end, box, side }, i) => {
   const flat = ['top', 'bottom'].includes(side), start = flat ? box.x : box.y, size = flat ? box.w : box.h;
   edge[end] = start + size * (i + 1) / (list.length + 1) + (edge.options.shift || 0);
  });
 }
 for (const edge of edges) edge.q += edge.options.shiftTo || 0;
 const point = (box, side, at) => side === 'top' ? [at, box.y] : side === 'bottom' ? [at, box.y + box.h] : side === 'left' ? [box.x, at] : [box.x + box.w, at];
 const drawn = [], labels = [];
 for (const edge of edges) {
  const from = point(edge.a, edge.sides[0], edge.p), to = point(edge.b, edge.sides[1], edge.q);
  let path;
  if (edge.straight) path = [from, to];
  else if (edge.vertical) {
   const same = edge.sides[0] === edge.sides[1];
   const leg = same ? (edge.sides[0] === 'top' ? Math.min(from[1], to[1]) - 20 : Math.max(from[1], to[1]) + 20)
    : edge.options.leg === 'target' ? to[1] + (edge.sides[1] === 'top' ? -1 : 1) * 24
     : from[1] + (edge.sides[0] === 'bottom' ? 1 : -1) * 24;
   const mid = leg + (edge.options.at || 0);
   path = [from, [from[0], mid], [to[0], mid], to];
  } else if (edge.horizontal) {
   const same = edge.sides[0] === edge.sides[1];
   const mid = (same ? (edge.sides[0] === 'left' ? Math.min(from[0], to[0]) - 16 : Math.max(from[0], to[0]) + 16) : (from[0] + to[0]) / 2) + (edge.options.at || 0);
   path = [from, [mid, from[1]], [mid, to[1]], to];
  } else path = ['top', 'bottom'].includes(edge.sides[0]) ? [from, [from[0], to[1]], to] : [from, [to[0], from[1]], to];
  path = path.filter((p, i) => !i || Math.abs(p[0] - path[i - 1][0]) + Math.abs(p[1] - path[i - 1][1]) > .5);
  const segments = path.slice(1).map((p, i) => ({ x: Math.min(p[0], path[i][0]), y: Math.min(p[1], path[i][1]), w: Math.abs(p[0] - path[i][0]), h: Math.abs(p[1] - path[i][1]) }));
  for (const box of boxes.values()) for (const s of segments) {
   const thick = { x: s.x - 1, y: s.y - 1, w: s.w + 2, h: s.h + 2 };
   if (overlap(thick, box, 2.5)) problems.push(`${spec.id}: line ${edge.a.id} -> ${edge.b.id} crosses box ${box.id}`);
  }
  height = Math.max(height, ...path.map(p => p[1] + MARGIN));
  const color = edge.options.tone ? tone(edge.options.tone)[1] : '#55697d';
  drawn.push(`<path d="${path.map((p, i) => `${i ? 'L' : 'M'}${round(p[0])} ${round(p[1])}`).join('')}" fill="none" stroke="${color}" stroke-width="1.6"${edge.options.dash ? ' stroke-dasharray="6 4"' : ''}/>`
   + arrowHead(...to, edge.sides[1], color) + (edge.options.both ? arrowHead(...from, edge.sides[0], color) : ''));
  if (edge.text) {
   const s = segments.reduce((best, one) => one.w + one.h > best.w + best.h ? one : best);
   const lines = String(edge.text).split('\n');
   const w = Math.max(...lines.map(line => textWidth(line, 11))) + 8, h = lines.length * 14 + 2;
   const box = { x: s.x + s.w / 2 - w / 2 + (edge.options.tx || 0), y: s.y + s.h / 2 - h / 2 + (edge.options.ty || 0), w, h, text: edge.text };
   for (const other of boxes.values()) if (overlap(box, other)) problems.push(`${spec.id}: label "${edge.text}" covers box ${other.id}`);
   for (const other of labels) if (overlap(box, other, 1)) problems.push(`${spec.id}: labels "${edge.text}" and "${other.text}" overlap`);
   for (const zone of zones) if (overlap(box, { x: zone.x, y: zone.y, w: textWidth(zone.label, 12, true) + 16, h: 18 }, 1)) problems.push(`${spec.id}: label "${edge.text}" covers the name of zone ${zone.label}`);
   if (box.x < 4 || box.x + box.w > WIDTH - 4) problems.push(`${spec.id}: label "${edge.text}" leaves the page`);
   labels.push(box);
   box.svg = `<rect x="${round(box.x)}" y="${round(box.y)}" width="${round(w)}" height="${h}" rx="3" fill="${PAPER}" fill-opacity=".93"/>` + label(lines, box.x + w / 2, box.y + 11.5, 11, { fill: MUTED, gap: 14 });
  }
 }
 const body = heading(spec.title)
  + zones.map(zone => `<rect x="${round(zone.x)}" y="${round(zone.y)}" width="${round(zone.w)}" height="${round(zone.h)}" rx="10" fill="${tone(zone.tone)[0]}" fill-opacity=".45" stroke="${tone(zone.tone)[1]}" stroke-opacity=".55" stroke-dasharray="5 4"/>`
   ).join('')
  + drawn.join('')
  + zones.map(zone => `<rect x="${round(zone.x + 6)}" y="${round(zone.y + 4)}" width="${round(textWidth(zone.label, 12, true) + 8)}" height="16" rx="3" fill="${tone(zone.tone)[0]}" fill-opacity=".9"/>` + label([zone.label], zone.x + 10, zone.y + 16, 12, { bold: true, anchor: 'start', fill: tone(zone.tone)[1] })).join('')
  + [...boxes.values()].map(box => {
   const [fill, line] = tone(box.tone);
   const used = box.title.length * 17 + (box.lines.length ? 3 + box.lines.length * 15 : 0), top = box.y + (box.h - used) / 2;
   return `<rect x="${round(box.x)}" y="${round(box.y)}" width="${round(box.w)}" height="${round(box.h)}" rx="8" fill="${fill}" stroke="${line}" stroke-width="1.4"/>`
    + label(box.title, box.x + box.w / 2, top + 13, TITLE, { bold: true, gap: 17 })
    + label(box.lines, box.x + box.w / 2, top + box.title.length * 17 + 14, LINE, { fill: MUTED, gap: 15 });
  }).join('')
  + labels.map(one => one.svg).join('');
 return { id: spec.id, title: spec.title, alt: spec.alt, svg: page(spec, height, body), problems, width: WIDTH, height: Math.ceil(height) };
}

/**
 * spec: { id, title, alt, people: [{ id, title, line?, tone }],
 *  steps: [[from, to, text, { dash? }] | { section: text } | { note: text, over: [first, last] }] }
 */
export function sequence(spec) {
 const problems = [];
 const count = spec.people.length, slot = (WIDTH - 2 * MARGIN) / count, width = slot - 16;
 const at = new Map(spec.people.map((person, i) => [person.id, MARGIN + slot * (i + .5)]));
 const x = id => { if (!at.has(id)) throw new Error(`${spec.id}: no participant ${id}`); return at.get(id); };
 const heads = spec.people.map(person => ({ ...person, ...measure({ title: person.title, lines: person.line ? [person.line] : [] }, width) }));
 const headHeight = Math.max(...heads.map(head => head.h));
 let y = HEAD + 8 + headHeight + 14;
 const parts = [];
 for (const step of spec.steps) {
  if (step.section) {
   parts.push(`<rect x="${MARGIN}" y="${y + 2}" width="${WIDTH - 2 * MARGIN}" height="22" rx="5" fill="#e8eef5"/>` + label([step.section], MARGIN + 10, y + 17, 12, { bold: true, anchor: 'start', fill: '#2d4965' }));
   y += 32;
  } else if (step.note) {
   const from = x(step.over[0]) - width / 2, to = x(step.over.at(-1)) + width / 2;
   const lines = wrap(step.note, to - from - 20, LINE);
   parts.push(`<rect x="${round(from)}" y="${y}" width="${round(to - from)}" height="${lines.length * 15 + 12}" rx="5" fill="#fff7df" stroke="#d9b45a"/>` + label(lines, (from + to) / 2, y + 17, LINE, { gap: 15 }));
   y += lines.length * 15 + 22;
  } else {
   const [from, to, text, options = {}] = step;
   const a = x(from), b = x(to), self = from === to;
   const room = self ? Math.min(slot * 1.5, WIDTH - MARGIN - a - 34) : Math.max(Math.abs(a - b) - 16, slot - 14);
   const lines = wrap(text, room, LINE);
   for (const line of lines) if (textWidth(line, LINE) > room + 6) problems.push(`${spec.id}: message text is too wide: ${line}`);
   const middle = self ? a + 34 : (a + b) / 2;
   const w = Math.max(...lines.map(line => textWidth(line, LINE))) + 6;
   const textX = self ? middle - 2 : middle - w / 2;
   if (self) y += 4;
   parts.push(`<rect x="${round(textX)}" y="${y - 1}" width="${round(w)}" height="${lines.length * 15 + 1}" fill="${PAPER}" fill-opacity=".93"/>`
    + label(lines, self ? middle : middle, y + 11, LINE, { gap: 15, anchor: self ? 'start' : 'middle' }));
   if (self) {
    const h = Math.max(18, lines.length * 15);
    parts.push(`<path d="M${round(a)} ${y + 2}h24v${h - 4}h-24" fill="none" stroke="#55697d" stroke-width="1.6"/>` + arrowHead(a, y + h - 2, 'right', '#55697d'));
    y += h + 12;
   } else {
    y += lines.length * 15 + 5;
    parts.push(`<path d="M${round(a)} ${y}H${round(b)}" stroke="#55697d" stroke-width="1.6" fill="none"${options.dash ? ' stroke-dasharray="6 4"' : ''}/>` + arrowHead(b, y, a < b ? 'left' : 'right', '#55697d'));
    y += 13;
   }
  }
 }
 const height = y + 14;
 const body = heading(spec.title)
  + heads.map((head, i) => {
   const middle = MARGIN + slot * (i + .5), [fill, line] = tone(head.tone);
   return `<path d="M${round(middle)} ${HEAD + 8 + headHeight}V${round(y + 2)}" stroke="${line}" stroke-opacity=".45" stroke-dasharray="4 4"/>`
    + `<rect x="${round(middle - width / 2)}" y="${HEAD + 8}" width="${round(width)}" height="${headHeight}" rx="8" fill="${fill}" stroke="${line}" stroke-width="1.4"/>`
    + label(head.title, middle, HEAD + 8 + PAD + 12, TITLE, { bold: true, gap: 17 })
    + label(head.lines, middle, HEAD + 8 + PAD + head.title.length * 17 + 14, LINE, { fill: MUTED, gap: 15 });
  }).join('') + parts.join('');
 return { id: spec.id, title: spec.title, alt: spec.alt, svg: page(spec, height, body), problems, width: WIDTH, height: Math.ceil(height) };
}
