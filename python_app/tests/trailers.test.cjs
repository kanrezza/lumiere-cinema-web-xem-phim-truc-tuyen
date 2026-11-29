'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const loadFrontend = require('./load-frontend.cjs');

const origin = 'https://lumiere.example';
const embed = 'https://www.youtube-nocookie.com/embed/abcdefghijk';
const playerSource = `${embed}?autoplay=1&rel=0&enablejsapi=1&origin=${encodeURIComponent(origin)}`;

function page(fetch = () => { assert.fail('binding trailer links must not load metadata or media'); }) {
  const handlers = new Map();
  const opened = [];
  class Element {
    constructor(link) { this.link = link; }
    closest(selector) {
      assert.equal(selector, 'a[data-trailer-open]');
      return this.link;
    }
  }
  const document = {
    addEventListener: (type, handler) => {
      assert.equal(handlers.has(type), false);
      handlers.set(type, handler);
    },
    removeEventListener: (type, handler) => {
      assert.equal(handlers.get(type), handler);
      handlers.delete(type);
    },
  };
  const api = loadFrontend('shared/trailers.ts', {Element, document, URL, location: {origin}, fetch});
  const unbind = api.bindTrailerTriggers(request => opened.push(request));
  function target({endpoint = '/movies/phim/trailer-data/', href = '/movies/phim/trailer/', title = 'Phim', target = '', download = false, marked = true} = {}) {
    const link = {
      dataset: {trailerEndpoint: endpoint, trailerTitle: title}, target,
      getAttribute: name => { assert.equal(name, 'href'); return href; },
      hasAttribute: name => { assert.equal(name, 'download'); return download; },
    };
    return new Element(marked ? link : null);
  }
  function activate(overrides = {}) {
    const event = {
      button: 0, defaultPrevented: false, target: target(),
      preventDefault() { this.defaultPrevented = true; },
      ...overrides,
    };
    handlers.get('click')?.(event);
    return event;
  }
  return {...api, handlers, opened, target, activate, unbind};
}

test('trailer delegation does no preload and handles card links inserted after binding', () => {
  const {handlers, opened, activate, target, unbind} = page();
  assert.deepEqual([...handlers.keys()], ['click']);
  assert.equal(opened.length, 0);
  assert.equal(activate().defaultPrevented, true);
  assert.equal(activate({detail: 0, target: target({endpoint: '/movies/new/trailer-data/', title: 'Phim mới'})}).defaultPrevented, true);
  assert.equal(opened.length, 2);
  assert.equal(opened[1].endpoint, `${origin}/movies/new/trailer-data/`);
  assert.equal(opened[1].title, 'Phim mới');
  unbind();
  assert.equal(handlers.size, 0);
});

test('modifier, middle, download, new-tab and unmarked links retain native navigation', () => {
  const {activate, opened, target} = page();
  for (const event of [
    {button: 1}, {button: 2}, {ctrlKey: true}, {metaKey: true}, {shiftKey: true}, {altKey: true},
    {target: null}, {target: target({marked: false})}, {target: target({download: true})},
    {target: target({target: '_blank'})},
  ]) assert.equal(activate(event).defaultPrevented, false);
  activate({defaultPrevented: true});
  assert.equal(opened.length, 0);
});

test('malformed or external trailer endpoints and fallback links are not intercepted', () => {
  const {activate, opened, target} = page();
  for (const endpoint of ['', 'javascript:alert(1)', '//external.example/data/', 'https://external.example/data/', '/\\external.example/data/']) {
    assert.equal(activate({target: target({endpoint})}).defaultPrevented, false);
  }
  for (const href of ['', 'javascript:alert(1)', 'https://external.example/trailer/']) {
    assert.equal(activate({target: target({href})}).defaultPrevented, false);
  }
  assert.equal(opened.length, 0);
});

test('only the canonical privacy-enhanced YouTube embed is accepted and its parameters are controlled', () => {
  const {youtubeTrailerUrl} = page();
  assert.equal(youtubeTrailerUrl(`${embed}?autoplay=0&origin=https://external.example#ignored`), playerSource);
  for (const value of [
    null, {}, '', 'javascript:alert(1)', 'http://www.youtube-nocookie.com/embed/abcdefghijk',
    'https://www.youtube.com/embed/abcdefghijk', 'https://www.youtube-nocookie.com.evil.example/embed/abcdefghijk',
    'https://user:password@www.youtube-nocookie.com/embed/abcdefghijk',
    `${embed}/extra`, 'https://www.youtube-nocookie.com/embed/abcdefghij',
  ]) assert.equal(youtubeTrailerUrl(value), undefined);
});

test('local MP4 takes priority while external media and poster URLs cannot be embedded', () => {
  const {parseTrailerMedia} = page();
  const file = parseTrailerMedia({title: '  Phim  ', video_url: '/media/trailer.mp4', embed_url: embed, poster_url: '/media/poster.jpg', credit: 'Tác giả'});
  assert.equal(file.kind, 'file');
  assert.equal(file.source, `${origin}/media/trailer.mp4`);
  assert.equal(file.poster, `${origin}/media/poster.jpg`);
  assert.equal(file.title, 'Phim');
  assert.equal(file.credit, 'Tác giả');
  assert.equal(file.external, undefined);
  const youtube = parseTrailerMedia({video_url: 'https://external.example/movie.mp4', embed_url: embed, poster_url: '//external.example/poster.jpg', external_url: 'javascript:alert(1)'});
  assert.equal(youtube.kind, 'youtube');
  assert.equal(youtube.poster, undefined);
  assert.equal(youtube.external, 'https://www.youtube.com/watch?v=abcdefghijk');
  assert.equal(youtube.title, 'Trailer phim');
  for (const payload of [null, {}, {video_url: 'javascript:alert(1)'}, {embed_url: 'https://www.youtube.com/watch?v=abcdefghijk'}]) {
    assert.throws(() => parseTrailerMedia(payload), /Missing trailer|Unsupported trailer/);
  }
});

test('metadata loading uses same-origin JSON and forwards the abort signal', async () => {
  const requests = [];
  const {fetchTrailerMedia} = page(async (url, options) => {
    requests.push({url, options});
    return {ok: true, redirected: false, json: async () => ({title: 'Phim', embed_url: embed})};
  });
  const controller = new AbortController();
  const media = await fetchTrailerMedia('/movies/phim/trailer-data/', controller.signal);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, `${origin}/movies/phim/trailer-data/`);
  assert.equal(requests[0].options.credentials, 'same-origin');
  assert.equal(requests[0].options.headers.Accept, 'application/json');
  assert.equal(requests[0].options.signal, controller.signal);
  assert.equal(media.source, playerSource);
  await assert.rejects(fetchTrailerMedia('https://external.example/data/', controller.signal), /Unsupported trailer endpoint/);
  assert.equal(requests.length, 1);
});

test('metadata failures, redirects and aborted requests reject without creating media', async () => {
  for (const response of [{ok: false}, {ok: true, redirected: true}]) {
    const {fetchTrailerMedia} = page(async () => ({...response, json() { assert.fail('failed responses must not become media'); }}));
    await assert.rejects(fetchTrailerMedia('/movies/phim/trailer-data/', new AbortController().signal), /Trailer unavailable/);
  }
  const {fetchTrailerMedia} = page((_url, {signal}) => new Promise((_resolve, reject) => {
    signal.addEventListener('abort', () => reject(signal.reason), {once: true});
  }));
  const controller = new AbortController();
  const loading = fetchTrailerMedia('/movies/phim/trailer-data/', controller.signal);
  controller.abort();
  await assert.rejects(loading, {name: 'AbortError'});
});

test('closing media pauses local playback, releases all sources and clears iframe playback immediately', () => {
  const {stopTrailerMedia} = page();
  const calls = [];
  const source = {removeAttribute: name => calls.push(`source:${name}`)};
  const video = {
    pause: () => calls.push('pause'),
    removeAttribute: name => calls.push(`video:${name}`),
    querySelectorAll: selector => { assert.equal(selector, 'source'); return [source]; },
    load: () => calls.push('load'),
  };
  const iframe = {removeAttribute: name => calls.push(`iframe:${name}`)};
  stopTrailerMedia({querySelectorAll: selector => selector === 'video' ? [video] : [iframe]});
  assert.deepEqual(calls, ['pause', 'video:src', 'source:src', 'load', 'iframe:src']);
});
