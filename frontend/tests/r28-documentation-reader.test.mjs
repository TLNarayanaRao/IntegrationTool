import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const code = fs.readFileSync(new URL('../public/help/documentation.js', import.meta.url), 'utf8');

class Item {
  constructor(tag) { Object.assign(this, { tagName: tag.toUpperCase(), children: [], attributes: {}, dataset: {}, className: '' }); }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(name, value) { this.attributes[name] = value; }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener() {}
  focus() {}
  get classList() {
    const names = new Set(this.className.split(' ').filter(Boolean));
    return { toggle: name => { const on = !names.delete(name) && !!names.add(name); this.className = [...names].join(' '); return on; } };
  }
  set textContent(value) { this.children = [String(value)]; }
  get textContent() { return this.children.map(item => typeof item === 'string' ? item : item.textContent).join(''); }
  all(tag) { return this.children.flatMap(item => typeof item === 'string' ? [] : [...item.tagName === tag.toUpperCase() ? [item] : [], ...item.all(tag)]); }
  querySelectorAll(selector) { return this.all(selector.split('[')[0]); }
  querySelector(selector) { return this.querySelectorAll(selector)[0]; }
}

/** Run the reader with these blocks on its overview page. */
function show(blocks, page = {}, more = []) {
  const ids = new Map(), element = id => ids.get(id) ?? ids.set(id, new Item('div')).get(id);
  const document = { createElement: tag => new Item(tag), createTextNode: text => String(text), getElementById: element, querySelector: element, addEventListener() {}, documentElement: new Item('html'), body: new Item('body') };
  const window = { addEventListener() {}, MINA_DOCUMENTATION: { version: '1', fingerprint: 'abcdef1234567890', counts: {}, pages: [
    { id: 'overview', title: 'Overview', category: 'Start', sections: [{ title: 'Main', blocks }], ...page },
    { id: 'guide-setup', title: 'Setup', category: 'Start', source: 'docs/SETUP.md', sections: [{ title: 'Main', blocks: [] }] }, ...more] } };
  vm.runInNewContext(code, { window, document, location: { hash: '' }, setTimeout, clearTimeout, URL, localStorage: { getItem() {}, setItem() {} }, matchMedia: () => ({ matches: false, addEventListener() {} }) });
  return { main: element('content'), element };
}

test('a diagram is a picture with a description and can be enlarged', () => {
  const { main, element } = show([{ kind: 'diagram', src: 'diagrams/context.svg', title: 'System context', text: 'Who uses MINA', width: 940, height: 500 }], { manual: 'architecture' });
  const [image] = main.all('img'), [figure] = main.all('figure'), [zoom] = figure.all('button');
  assert.deepEqual([image.src, image.alt, image.width], ['diagrams/context.svg', 'Who uses MINA', 940]);
  assert.equal(zoom.textContent, 'Enlarge');
  zoom.onclick();
  assert.equal(figure.className, 'diagram large');
  assert.deepEqual([zoom.textContent, zoom.attributes['aria-pressed']], ['Fit to page', 'true']);
  zoom.onclick();
  assert.equal(figure.className, 'diagram');
  assert.equal(element('pdf-download').href, 'MINA-Architecture.pdf');
});

test('a diagram outside the bundled folder is never loaded', () => {
  for (const src of ['https://example.com/a.svg', 'diagrams/../../x.svg', 'javascript:alert(1)', 'diagrams/a.svg?x=1'])
    assert.equal(show([{ kind: 'diagram', src, title: 'x', text: 'x' }]).main.all('img').length, 0, src);
});

test('bold and code are shown as such, and nothing else becomes markup', () => {
  const { main } = show([
    { kind: 'text', text: 'Set **Response format** to `application/json` in [Setup](SETUP.md), not <img src=x>.' },
    { kind: 'table', columns: ['Name'], rows: [['`${last.total}` and **two**']] },
    { kind: 'text', text: 'Two ** stars and one ` tick stay.' },
    { kind: 'code', text: '**not bold** `raw`' }]);
  const section = main.all('section')[0];
  assert.deepEqual(section.all('strong').map(item => item.textContent), ['Response format', 'two']);
  assert.deepEqual(section.all('code').map(item => item.textContent), ['application/json', '${last.total}']);
  assert.equal(section.all('a')[0].href, '#guide-setup');
  assert.equal(section.all('img').length, 0);
  assert.match(section.textContent, /not <img src=x>\./);
  assert.match(section.textContent, /Two \*\* stars and one ` tick stay\./);
  assert.equal(section.all('pre')[0].textContent, '**not bold** `raw`');
});

test('a search shows the topic that was meant before the topics that only mention it', () => {
  const pages = [...Array(8)].map((_, i) => ({ id: `other-${i}`, title: `Other ${i}`, category: 'Start', sections: [{ title: 'Main', blocks: [{ kind: 'text', text: 'A sub task has properties.' }] }] }));
  const { element } = show([], {}, [...pages, { id: 'tasks', title: 'Tasks, Sub Tasks and properties', category: 'Studio', sections: [{ title: 'Main', blocks: [] }] }]);
  const tree = element('tree'), topics = () => tree.all('a').map(item => item.dataset.topic);
  assert.equal(topics().filter(id => id === 'tasks').length, 1);
  return new Promise((resolve, reject) => {
    element('search').oninput({ target: { value: 'sub task properties' } });
    setTimeout(() => { try {
      assert.equal(tree.all('summary')[0].textContent, 'Best matches');
      assert.equal(topics()[0], 'tasks');
      assert.equal(element('result-count').textContent, '9 of 11 topics');
      resolve();
    } catch (error) { reject(error); } }, 250);
  });
});
