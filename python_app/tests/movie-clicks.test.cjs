'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const loadFrontend = require('./load-frontend.cjs');

function page({token = '', cookie = 'csrftoken=cookie-token', fail = false} = {}) {
  const handlers = new Map();
  const requests = [];
  class Element {
    constructor(link) { this.link = link; }
    closest(selector) {
      assert.equal(selector, 'a.movie-card-link[data-poster-click-url]');
      return this.link?.tracked ? this.link : null;
    }
  }
  const document = {
    cookie,
    querySelector: () => token ? {value: token} : null,
    addEventListener: (type, handler) => {
      assert.equal(handlers.has(type), false, 'one delegated handler per event type');
      handlers.set(type, handler);
    },
    removeEventListener: (type, handler) => {
      assert.equal(handlers.get(type), handler);
      handlers.delete(type);
    },
  };
  const {bindMoviePosterClicks} = loadFrontend('shell/movie-clicks.ts', {
    Element, document, URL, location: {origin: 'https://lumiere.example'},
    fetch: (url, options) => {
      requests.push({url, options});
      return fail ? Promise.reject(new Error('offline')) : Promise.resolve({ok: true, status: 204});
    },
  });
  const unbind = bindMoviePosterClicks();
  function target({endpoint = '/movies/phim/poster-click/', href = '/movies/phim/', tracked = true} = {}) {
    return new Element({tracked, dataset: {posterClickUrl: endpoint}, getAttribute: () => href});
  }
  function activate(overrides = {}) {
    const event = {
      type: 'click', button: 0, isTrusted: true, defaultPrevented: false, detail: 1,
      target: target(),
      preventDefault() { assert.fail('movie navigation must remain native'); },
      ...overrides,
    };
    handlers.get(event.type)?.(event);
    return event;
  }
  return {handlers, requests, target, activate, unbind};
}

test('binding only delegates activation events and does not count page loading', () => {
  const {handlers, requests, unbind} = page();
  assert.deepEqual([...handlers.keys()], ['click', 'auxclick']);
  assert.equal(handlers.get('click'), handlers.get('auxclick'));
  assert.equal(requests.length, 0);
  unbind();
  assert.equal(handlers.size, 0);
});

test('poster, title, native keyboard, Ctrl/Cmd and middle activation each POST once without blocking navigation', () => {
  const {activate, requests, target} = page({token: 'form-token'});
  for (const activation of [
    {}, {detail: 0}, {ctrlKey: true}, {metaKey: true}, {type: 'auxclick', button: 1},
    // A card inserted by catalog filtering is handled without another binding.
    {target: target({endpoint: '/movies/new-card/poster-click/', href: '/movies/new-card/'})},
  ]) activate(activation);
  assert.equal(requests.length, 6);
  for (const {url, options} of requests) {
    assert.equal(new URL(url).origin, 'https://lumiere.example');
    assert.equal(options.method, 'POST');
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.keepalive, true);
    assert.equal(options.headers['X-CSRFToken'], 'form-token');
  }
  assert.equal(requests.at(-1).url, 'https://lumiere.example/movies/new-card/poster-click/');
});

test('right clicks, prevented events, synthetic clicks and links outside the marked card do not count', () => {
  const {activate, requests, target} = page();
  for (const event of [
    {button: 2}, {type: 'auxclick', button: 2}, {button: 1}, {type: 'auxclick', button: 0},
    {defaultPrevented: true}, {isTrusted: false}, {target: null},
    {target: target({tracked: false})}, // Trailer, quick view, playback and unrelated links have no marker.
  ]) activate(event);
  assert.equal(requests.length, 0);
});

test('external and malformed metadata cannot receive the CSRF token', () => {
  const {activate, requests, target} = page();
  for (const endpoint of ['', 'https://external.example/collect/', '//external.example/collect/', 'javascript:alert(1)', '/\\external.example/collect/']) {
    activate({target: target({endpoint})});
  }
  activate({target: target({href: 'https://external.example/movie/'})});
  assert.equal(requests.length, 0);
});

test('anonymous clicks use the CSRF cookie and network failure leaves navigation alone', async () => {
  const {activate, requests} = page({fail: true});
  const event = activate();
  assert.equal(requests[0].options.headers['X-CSRFToken'], 'cookie-token');
  assert.equal(event.defaultPrevented, false);
  await Promise.resolve();
});
