'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const loadFrontend = require('./load-frontend.cjs');

function language(lang) {
  const document = {documentElement: {lang}};
  return {...loadFrontend('shared/i18n.ts', {document}), document};
}

test('UI language defaults to Vietnamese for older pages, mocks and unsupported languages', () => {
  for (const globals of [{}, {document: {}}, {document: {documentElement: {lang: 'fr'}}}]) {
    const api = loadFrontend('shared/i18n.ts', globals);
    assert.equal(api.interfaceLanguage(), 'vi');
    assert.equal(api.uiText('Đã yêu thích'), 'Đã yêu thích');
  }
});

test('English is read from the active document and does not leak into later Vietnamese requests', () => {
  const api = language('en-GB');
  assert.equal(api.uiText('Đã yêu thích'), 'Favorited');
  assert.equal(api.uiLocale(), 'en-GB');
  assert.equal(api.uiText('Tủ phim'), 'My library');
  api.document.documentElement.lang = 'vi';
  assert.equal(api.uiText('Đã yêu thích'), 'Đã yêu thích');
  assert.equal(api.uiLocale(), 'vi-VN');
});

test('English interpolation preserves names and user-provided text exactly', () => {
  const api = language('en');
  const name = 'Tom và Jerry <img src=x> 1 films';
  assert.equal(api.uiText('Loại {p0} khỏi phòng?', {p0: name}), `Remove ${name} from the room?`);
  assert.equal(api.uiText(name), name);
  assert.equal(api.uiText('{p0} phim trong thư viện', {p0: 1}), '1 film in the library');
  assert.equal(api.uiText('{p0} phim trong thư viện', {p0: 6}), '6 films in the library');
  assert.equal(api.uiText('{p0} gợi ý tìm kiếm.', {p0: 1}), '1 search suggestion.');
  assert.equal(api.uiText('Unknown {name}', Object.create({name: 'inherited'})), 'Unknown {name}');
});

test('semantic labels and compound country labels translate without altering filter values', () => {
  const api = language('en');
  assert.equal(api.uiText('Hoạt hình'), 'Animation');
  assert.equal(api.uiText('Mỹ / Anh'), 'USA / UK');
  assert.equal(api.uiText('Cài đặt chất lượng và phụ đề'), 'Quality and subtitle settings');
  assert.equal(api.uiNoun('actors', 1), 'actor');
  assert.equal(api.uiNoun('actors', 2), 'actors');
});

test('the client catalog has translations and preserves interpolation placeholders', () => {
  const catalog = JSON.parse(fs.readFileSync(path.join(__dirname, '../frontend/src/shared/messages.en.json'), 'utf8'));
  assert.ok(Object.keys(catalog).length >= 400);
  for (const [source, translated] of Object.entries(catalog)) {
    assert.ok(translated.trim(), source);
    assert.deepEqual([...translated.matchAll(/\{(p\d+)\}/g)].map(x => x[1]).sort(), [...source.matchAll(/\{(p\d+)\}/g)].map(x => x[1]).sort(), source);
  }
});
