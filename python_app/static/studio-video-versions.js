(() => {
  const root = document.querySelector('[data-video-versions]');
  if (!root) return;
  const rows = new Map([...root.querySelectorAll('[data-version-id]')].map(row => [row.dataset.versionId, row]));
  const working = row => ['pending', 'processing'].includes(row.dataset.versionState);

  async function refresh() {
    try {
      const response = await fetch(root.dataset.statusUrl, {headers: {Accept: 'application/json'}, cache: 'no-store'});
      if (response.ok) {
        const updates = await response.json();
        for (const item of updates.versions) {
          const row = rows.get(item.id);
          if (!row || !working(row)) continue;
          row.dataset.versionState = item.state;
          row.querySelector('[data-version-stage]').textContent = item.stage;
          const progress = row.querySelector('[data-version-progress]');
          progress.hidden = item.percent === null;
          progress.value = item.percent ?? 0;
          if (!working(row)) row.querySelector('[data-version-reload]').hidden = false;
        }
      }
    } catch {
      // The next poll can recover when the connection returns.
    }
    if ([...rows.values()].some(working)) setTimeout(refresh, 5000);
  }
  if ([...rows.values()].some(working)) setTimeout(refresh, 5000);

  const preview = root.querySelector('[data-version-preview]');
  if (!preview) return;
  const video = preview.querySelector('video');
  const error = preview.querySelector('[data-preview-error]');
  let hls;
  let ready;

  function load(url) {
    const playing = !video.paused;
    const position = video.currentTime;
    error.textContent = '';
    hls?.destroy();
    if (ready) video.removeEventListener('loadedmetadata', ready);
    ready = () => {
      if (Number.isFinite(video.duration)) video.currentTime = Math.min(position, video.duration);
      if (playing) video.play().catch(() => {});
    };
    video.addEventListener('loadedmetadata', ready, {once: true});
    if (window.Hls?.isSupported()) {
      hls = new window.Hls();
      hls.on(window.Hls.Events.ERROR, (_event, data) => {
        if (data.fatal) error.textContent = preview.dataset.playerError;
      });
      hls.loadSource(url);
      hls.attachMedia(video);
    } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
      video.src = url;
    } else {
      error.textContent = preview.dataset.playerError;
    }
  }
  video.addEventListener('error', () => { error.textContent = preview.dataset.playerError; });
  preview.querySelector('select')?.addEventListener('change', event => load(event.target.value));
  load(video.dataset.src);
})();
