'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const loadFrontend = require('./load-frontend.cjs');

function page({saved = false, token = 'form-token', metaToken = 'meta-token', transport, lang = 'vi'} = {}) {
  const handlers = new Map();
  const requests = [];
  class HTMLFormElement {
    constructor({marked = true, endpoint = '/save/12/', complete = true} = {}) {
      this.marked = marked;
      this.endpoint = endpoint;
      this.complete = complete;
      this.dataset = {movieTitle: 'Phim của bạn'};
      this.label = {textContent: saved ? 'Đã yêu thích' : 'Yêu thích'};
      this.status = {hidden: true, textContent: ''};
      this.attributes = new Map([['aria-pressed', String(saved)], ['aria-label', 'Nhãn ban đầu']]);
      this.button = {
        disabled: false,
        querySelector: selector => { assert.equal(selector, '[data-favorite-label]'); return this.label; },
        getAttribute: name => this.attributes.get(name),
        setAttribute: (name, value) => this.attributes.set(name, value),
        removeAttribute: name => this.attributes.delete(name),
      };
    }
    matches(selector) { assert.equal(selector, '[data-movie-favorite]'); return this.marked; }
    getAttribute(name) { assert.equal(name, 'action'); return this.endpoint; }
    querySelector(selector) {
      if (!this.complete) return null;
      return selector === '[data-favorite-button]' ? this.button : this.status;
    }
  }
  const document = {
    documentElement: {lang},
    cookie: 'csrftoken=cookie-token',
    querySelector(selector) {
      if (selector === '[name=csrfmiddlewaretoken]') return token ? {value: token} : null;
      if (selector === 'meta[name="csrf-token"]') return metaToken ? {content: metaToken} : null;
      assert.fail(`Unexpected selector ${selector}`);
    },
    addEventListener: (type, handler) => { assert.equal(handlers.has(type), false); handlers.set(type, handler); },
    removeEventListener: (type, handler) => { assert.equal(handlers.get(type), handler); handlers.delete(type); },
  };
  const {bindMovieFavorites} = loadFrontend('public/favorites.ts', {
    HTMLFormElement, document, URL, URLSearchParams, location: {origin: 'https://lumiere.example'},
    fetch: (url, options) => {
      requests.push({url, options});
      if (transport) return transport(url, options);
      return Promise.resolve({ok: true, redirected: false, json: async () => ({saved: options.body.get('saved') === '1'})});
    },
  });
  const unbind = bindMovieFavorites();
  const form = new HTMLFormElement();
  function submit(target = form) {
    const event = {target, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }};
    const completion = handlers.get('submit')?.(event);
    return {event, completion};
  }
  return {form, makeForm: options => new HTMLFormElement(options), requests, handlers, submit, unbind};
}

test('favorite saves explicitly, updates its heart state and feedback without navigation, then removes explicitly', async () => {
  const {form, requests, submit, unbind, handlers} = page();
  assert.equal(requests.length, 0);
  const saving = submit();
  assert.equal(saving.event.defaultPrevented, true);
  assert.equal(form.button.disabled, true);
  assert.equal(form.attributes.get('aria-busy'), 'true');
  await saving.completion;
  assert.equal(requests[0].url, 'https://lumiere.example/save/12/');
  assert.equal(requests[0].options.method, 'POST');
  assert.equal(requests[0].options.credentials, 'same-origin');
  assert.equal(requests[0].options.body.get('saved'), '1');
  assert.equal(requests[0].options.headers['X-CSRFToken'], 'form-token');
  assert.equal(requests[0].options.headers.Accept, 'application/json');
  assert.equal(form.attributes.get('aria-pressed'), 'true');
  assert.equal(form.attributes.get('aria-label'), 'Bỏ Phim của bạn khỏi yêu thích');
  assert.equal(form.label.textContent, 'Đã yêu thích');
  assert.match(form.status.textContent, /Đã thêm vào/);
  assert.equal(form.status.hidden, false);
  assert.equal(form.button.disabled, false);
  assert.equal(form.attributes.has('aria-busy'), false);
  await submit().completion;
  assert.equal(requests[1].options.body.get('saved'), '0');
  assert.equal(form.attributes.get('aria-pressed'), 'false');
  assert.equal(form.label.textContent, 'Yêu thích');
  assert.match(form.status.textContent, /Đã bỏ khỏi/);
  unbind();
  assert.equal(handlers.size, 0);
});

test('English favorite actions preserve the film title and update both accessible states', async () => {
  const {form, submit} = page({lang: 'en'});
  form.dataset.movieTitle = 'Tom và Jerry: Bay đến Sao Hỏa';
  await submit().completion;
  assert.equal(form.label.textContent, 'Favorited');
  assert.equal(form.attributes.get('aria-label'), 'Remove Tom và Jerry: Bay đến Sao Hỏa from favorites');
  await submit().completion;
  assert.equal(form.label.textContent, 'Favorite');
  assert.equal(form.attributes.get('aria-label'), 'Add Tom và Jerry: Bay đến Sao Hỏa to favorites');
});

test('repeated submits during a pending save are suppressed and the server response is authoritative', async () => {
  let resolve;
  const {form, requests, submit} = page({transport: () => new Promise(done => { resolve = done; })});
  const saving = submit();
  const repeated = submit();
  assert.equal(repeated.event.defaultPrevented, true);
  assert.equal(requests.length, 1);
  assert.equal(form.attributes.get('aria-pressed'), 'false');
  resolve({ok: true, redirected: false, json: async () => ({saved: false})});
  await saving.completion;
  assert.equal(form.attributes.get('aria-pressed'), 'false');
  assert.equal(form.label.textContent, 'Yêu thích');
  assert.equal(form.button.disabled, false);
});

test('failed, redirected and malformed responses preserve saved state and allow an explicit retry', async () => {
  for (const response of [
    () => Promise.reject(new Error('offline')),
    () => Promise.resolve({ok: false}),
    () => Promise.resolve({ok: true, redirected: true}),
    () => Promise.resolve({ok: true, json: async () => ({saved: 'false'})}),
  ]) {
    const {form, requests, submit} = page({saved: true, transport: response});
    await submit().completion;
    assert.equal(form.attributes.get('aria-pressed'), 'true');
    assert.equal(form.attributes.get('aria-label'), 'Nhãn ban đầu');
    assert.equal(form.label.textContent, 'Đã yêu thích');
    assert.equal(form.button.disabled, false);
    assert.equal(form.attributes.has('aria-busy'), false);
    assert.equal(form.dataset.favoriteError, 'true');
    assert.match(form.status.textContent, /Vui lòng thử lại/);
    await submit().completion;
    assert.equal(requests.length, 2);
    assert.equal(requests[0].options.body.get('saved'), '0');
    assert.equal(requests[1].options.body.get('saved'), '0');
  }
});

test('only complete local favorite forms are enhanced, including forms inserted after binding', async () => {
  const {requests, makeForm, submit} = page();
  for (const target of [null, {}, makeForm({marked: false}), makeForm({complete: false}),
    ...['', 'javascript:alert(1)', 'https://external.example/save/', '//external.example/save/'].map(endpoint => makeForm({endpoint})),
  ]) {
    const result = submit(target);
    await result.completion;
    assert.equal(result.event.defaultPrevented, false);
  }
  assert.equal(requests.length, 0);
  const added = makeForm({endpoint: '/save/99/'});
  await submit(added).completion;
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, 'https://lumiere.example/save/99/');
  assert.equal(added.attributes.get('aria-pressed'), 'true');
});

test('favorite requests use the global CSRF meta token, then the cookie when no form field is available', async () => {
  for (const [metaToken, expected] of [['meta-token', 'meta-token'], ['', 'cookie-token']]) {
    const {requests, submit} = page({token: '', metaToken});
    await submit().completion;
    assert.equal(requests[0].options.headers['X-CSRFToken'], expected);
  }
});
