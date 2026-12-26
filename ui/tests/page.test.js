import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { load } from './load.js';

const page = load('MATH_SYMBOLS', 'SUPERS', 'SUBS', 'ULTRA_CUES', 'SMART_CUES');

test('a reply is text, never markup', () => {
  const html = page.mdToHtml('<img src=x onerror=alert(1)> and `<b>`\n\n| <i>a</i> |\n|---|\n| <u>b</u> |');
  assert.doesNotMatch(html, /<(img|b|i|u)\b/);
  assert.match(html, /&lt;img src=x onerror=alert\(1\)&gt;/);
});

test('only web links and our own paths become links', () => {
  assert.match(page.inline('[docs](https://example.com/a)'), /<a href="https:\/\/example\.com\/a" target="_blank" rel="noopener noreferrer">docs<\/a>/);
  assert.equal(page.inline('[Plan](/api/document?name=p.pdf)'), '<a href="/api/document?name=p.pdf">Plan</a>');
  for (const target of ['javascript:alert(1)', '//evil.example/x', '/\\evil.example']) {
    assert.doesNotMatch(page.inline(`[x](${target})`), /<a /, target);
  }
});

test('a picture comes from our own paths only', () => {
  assert.match(page.inline('![fox](/api/image?name=fox.jpg)'), /<img src="\/api\/image\?name=fox\.jpg" alt="fox"/);
  for (const target of ['data:image/png;base64,AAAA', 'https://example.com/a.png', '//example.com/a.png']) {
    assert.doesNotMatch(page.inline(`![x](${target})`), /<img/, target);
  }
});

test('lists, headings, tables and code are drawn', () => {
  assert.equal(page.mdToHtml('- a\n- b'), '<ul><li>a</li><li>b</li></ul>');
  assert.equal(page.mdToHtml('1. a\n2. b'), '<ol><li>a</li><li>b</li></ol>');
  assert.equal(page.mdToHtml('# Title'), '<h3>Title</h3>');
  assert.match(page.mdToHtml('| a | b |\n|---|---|\n| 1 | 2 |'), /<th>a<\/th><th>b<\/th>.*<td>1<\/td><td>2<\/td>/);
  assert.equal(page.mdToHtml('```js\na < b\n```'), '<pre><code data-lang="js">a &lt; b\n</code></pre>');
});

test('maths is drawn inside its delimiters and nowhere else', () => {
  assert.match(page.mdToHtml('\\[ \\frac{754}{86982} \\approx 0.0087 \\]'), /class="num">754<.*class="den">86982<.*≈ 0\.0087/);
  assert.match(page.mdToHtml('\\(x^2\\)'), /x²/);
  assert.equal(page.mdToHtml('C:\\new\\table'), '<p>C:\\new\\table</p>');
});

test('the page says a reply aloud as the server would', () => {
  const file = new URL('../../tests/data/speech_cases.json', import.meta.url);
  for (const [text, spoken] of Object.entries(JSON.parse(readFileSync(file, 'utf8')).cases)) {
    assert.equal(page.speakable(text), spoken, text);
  }
});

test('the wait is coloured for the tier the words suggest', () => {
  assert.equal(page.estimateTier('hello there'), 'fast');
  assert.equal(page.estimateTier('why is the sky blue'), 'smart');
  assert.equal(page.estimateTier('solve this riddle'), 'ultra');
  assert.equal(page.estimateTier('ok '.repeat(36).trim()), 'smart');
  assert.equal(page.estimateTier(undefined), 'fast');
});

test('a saved chart keeps what it needs and no more', () => {
  const labels = Array.from({ length: 30 }, (_, i) => i);
  const { bar } = page.chartData({ chart: { kind: 'bar', title: 'T', labels, values: labels.map(String) } });
  assert.equal(bar.labels.length, 24);
  assert.equal(bar.values[3], 3);
  assert.equal(page.chartData({}), null);
  assert.equal(page.chartData(null), null);
});
