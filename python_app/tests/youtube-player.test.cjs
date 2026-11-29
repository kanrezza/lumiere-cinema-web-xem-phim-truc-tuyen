'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const loadFrontend = require('./load-frontend.cjs');

function page({previous} = {}) {
  const scripts = [];
  const inserted = [];
  const timers = new Map();
  const instances = [];
  let timerId = 0;
  const window = {onYouTubeIframeAPIReady: previous};
  const document = {
    scripts,
    createElement(name) {
      assert.equal(name, 'script');
      return {src: '', removed: false, remove() {
        this.removed = true;
        const index = scripts.indexOf(this);
        if (index >= 0) scripts.splice(index, 1);
      }};
    },
    head: {appendChild(script) { scripts.push(script); inserted.push(script); }},
  };
  class Player {
    constructor(frame, options) {
      this.frame = frame;
      this.options = options;
      this.destroyed = 0;
      instances.push(this);
    }
    destroy() { this.destroyed++; }
    fail(code) { this.options.events.onError({data: code}); }
  }
  const api = loadFrontend('shared/youtube-player.ts', {
    window, document, URL, DOMException,
    setTimeout(callback, delay) { assert.equal(delay, 8000); timers.set(++timerId, callback); return timerId; },
    clearTimeout(id) { timers.delete(id); },
  });
  function ready() {
    window.YT = {Player};
    window.onYouTubeIframeAPIReady?.();
  }
  function expire() {
    for (const callback of [...timers.values()]) callback();
  }
  return {...api, window, document, scripts, inserted, timers, instances, Player, ready, expire};
}

test('YouTube API is lazy, shared across observers, and preserves existing readiness callbacks', async () => {
  let previousCalls = 0;
  const previous = () => { previousCalls++; };
  const p = page({previous});
  assert.equal(p.inserted.length, 0);
  assert.equal(p.timers.size, 0);
  const firstFrame = {};
  const first = p.observeYouTubePlayer(firstFrame, () => {}, new AbortController().signal);
  const second = p.observeYouTubePlayer({}, () => {}, new AbortController().signal);
  assert.equal(p.inserted.length, 1);
  assert.equal(p.inserted[0].src, 'https://www.youtube.com/iframe_api');
  assert.equal(p.inserted[0].async, true);
  assert.equal(p.inserted[0].referrerPolicy, 'strict-origin-when-cross-origin');
  p.ready();
  const cleanups = await Promise.all([first, second]);
  assert.equal(previousCalls, 1);
  assert.equal(p.window.onYouTubeIframeAPIReady, previous);
  assert.equal(p.instances.length, 2);
  assert.equal(p.instances[0].frame, firstFrame);
  assert.equal(p.timers.size, 0);
  cleanups.forEach(cleanup => cleanup());
  const later = await p.observeYouTubePlayer({}, () => {}, new AbortController().signal);
  assert.equal(p.inserted.length, 1);
  later();
});

test('closing during API loading aborts only that observer and never constructs its player', async () => {
  const p = page();
  const controller = new AbortController();
  const first = p.observeYouTubePlayer({}, () => assert.fail('closed player received an error'), controller.signal);
  const second = p.observeYouTubePlayer({}, () => {}, new AbortController().signal);
  controller.abort();
  await assert.rejects(first, {name: 'AbortError'});
  p.ready();
  const cleanup = await second;
  assert.equal(p.instances.length, 1);
  cleanup();
});

test('already aborted observers never load scripts or construct a player', async () => {
  const p = page();
  const controller = new AbortController();
  controller.abort();
  await assert.rejects(p.observeYouTubePlayer({}, () => {}, controller.signal), {name: 'AbortError'});
  assert.equal(p.inserted.length, 0);
  assert.equal(p.instances.length, 0);
});

test('cleanup is idempotent, abort destroys playback once, and stale error events are ignored', async () => {
  const p = page();
  const errors = [];
  const controller = new AbortController();
  const pending = p.observeYouTubePlayer({}, code => errors.push(code), controller.signal);
  p.ready();
  const cleanup = await pending;
  const player = p.instances[0];
  player.fail(101);
  player.fail(150);
  player.fail('101');
  assert.deepEqual(errors, [101, 150]);
  controller.abort();
  cleanup();
  cleanup();
  player.fail(100);
  assert.equal(player.destroyed, 1);
  assert.deepEqual(errors, [101, 150]);
});

test('a failing API script restores callbacks and permits a fresh retry', async () => {
  const previous = () => {};
  const p = page({previous});
  const first = p.observeYouTubePlayer({}, () => {}, new AbortController().signal);
  p.inserted[0].onerror();
  await assert.rejects(first, /could not load/);
  assert.equal(p.inserted[0].removed, true);
  assert.equal(p.window.onYouTubeIframeAPIReady, previous);
  assert.equal(p.timers.size, 0);
  const second = p.observeYouTubePlayer({}, () => {}, new AbortController().signal);
  assert.equal(p.inserted.length, 2);
  assert.equal(p.inserted[1].src, 'https://www.youtube.com/iframe_api');
  p.ready();
  (await second)();
});

test('a child-script timeout retries only the canonical official widget source, without a bootstrap loading guard', async () => {
  const p = page();
  const first = p.observeYouTubePlayer({}, () => {}, new AbortController().signal);
  const widget = 'https://www.youtube.com/s/player/b485e332/www-widgetapi.vflset/www-widgetapi.js';
  p.scripts.push({src: 'https://www.youtube.com.evil.example/s/player/x/www-widgetapi.vflset/www-widgetapi.js'});
  p.scripts.push({src: 'https://www.youtube.com/s/player/x/www-widgetapi.vflset/www-widgetapi.js?untrusted=1'});
  p.scripts.push({src: widget});
  p.expire();
  await assert.rejects(first, /timed out/);
  assert.equal(p.timers.size, 0);
  const second = p.observeYouTubePlayer({}, () => {}, new AbortController().signal);
  assert.equal(p.inserted[1].src, widget);
  p.ready();
  (await second)();
});

test('one failing previous readiness callback cannot block the current observer', async () => {
  const previous = () => { throw new Error('unrelated widget'); };
  const p = page({previous});
  const pending = p.observeYouTubePlayer({}, () => {}, new AbortController().signal);
  p.ready();
  (await pending)();
  assert.equal(p.instances.length, 1);
  assert.equal(p.window.onYouTubeIframeAPIReady, previous);
});

test('an abort synchronously triggered during construction still destroys the completed instance once', async () => {
  const p = page();
  const controller = new AbortController();
  let destroyed = 0;
  p.window.YT = {Player: class {
    constructor() { controller.abort(); }
    destroy() { destroyed++; }
  }};
  const cleanup = await p.observeYouTubePlayer({}, () => {}, controller.signal);
  cleanup();
  assert.equal(destroyed, 1);
  assert.equal(p.inserted.length, 0);
});
