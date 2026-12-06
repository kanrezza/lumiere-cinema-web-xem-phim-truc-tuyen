(() => {
  const metadata = document.getElementById('playback-metrics');
  const video = document.getElementById('player');
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
  if (!metadata || !video || !csrf) return;

  const reported = new Set();
  let stallTimer;
  function record(event) {
    if (reported.has(event)) return;
    reported.add(event);
    const body = new URLSearchParams({event, token: metadata.dataset.token});
    fetch(metadata.dataset.url, {
      method: 'POST', headers: {'X-CSRFToken': csrf}, body, keepalive: true,
      credentials: 'same-origin',
    }).then(response => {
      if (!response.ok) reported.delete(event);
    }).catch(() => reported.delete(event));
  }

  const resetStall = () => clearTimeout(stallTimer);
  video.addEventListener('playing', () => {
    resetStall();
    record('start');
  });
  video.addEventListener('ended', () => {
    resetStall();
    if (video.played.length) record('finish');
  });
  for (const event of ['pause', 'seeking', 'emptied']) video.addEventListener(event, resetStall);
  for (const event of ['error', 'lumiere:playback-error']) {
    video.addEventListener(event, () => record('error'));
  }
  video.addEventListener('waiting', () => {
    resetStall();
    if (!reported.has('start') || video.seeking || video.paused || reported.has('stall')) return;
    stallTimer = setTimeout(() => {
      if (!video.paused && !video.seeking && video.readyState < 3) record('stall');
    }, 2000);
  });
})();
