(() => {
  'use strict';

  const root = document.querySelector('[data-video-batch]');
  if (!root) return;

  const form = root.querySelector('[data-batch-form]');
  const movie = form.querySelector('[data-batch-movie]');
  const season = form.querySelector('[data-batch-season]');
  const seasonField = form.querySelector('[data-batch-season-field]');
  const language = form.querySelector('[data-batch-language]');
  const pickers = [...form.querySelectorAll('[data-batch-picker]')];
  const status = root.querySelector('[data-batch-status]');
  const reviewButton = root.querySelector('[data-batch-review]');
  const queueButton = root.querySelector('[data-batch-queue]');
  const queueLink = root.querySelector('[data-batch-queue-link]');
  const results = root.querySelector('[data-batch-results]');
  const candidateList = root.querySelector('[data-batch-candidates]');
  const rowTemplate = root.querySelector('[data-batch-row]');
  const csrf = form.querySelector('[name=csrfmiddlewaretoken]').value;
  let rows = [];
  let files = [];
  let busy = false;

  function updateControls() {
    for (const input of [movie, season, language, ...pickers].filter(Boolean)) input.disabled = busy;
    reviewButton.disabled = busy || !movie.value || !files.length || files.length > Number(root.dataset.limit);
    for (const row of rows) row.checkbox.disabled = busy || row.element.dataset.state === 'queued';
    queueButton.disabled = busy || !rows.some(row => row.checkbox.checked && !row.checkbox.disabled);
  }

  function resetReview() {
    rows = [];
    results.hidden = true;
    seasonField.hidden = !movie.value || Boolean(movie.selectedOptions[0].dataset.season);
    status.textContent = files.length > Number(root.dataset.limit) ? root.dataset.tooMany : '';
    updateControls();
  }

  for (const picker of pickers) {
    picker.addEventListener('change', () => {
      for (const other of pickers) {
        if (other !== picker) other.value = '';
      }
      files = [...picker.files].filter(file => /\.(mp4|mkv|mov|webm|srt|vtt)$/i.test(file.name));
      resetReview();
      if (!files.length) status.textContent = root.dataset.noFiles;
    });
  }
  for (const field of [movie, season, language].filter(Boolean)) field.addEventListener('change', resetReview);
  resetReview();

  function shortList(kind, entries, describe) {
    const section = root.querySelector(`[data-batch-${kind}-wrap]`);
    const list = section.querySelector(`[data-batch-${kind}]`);
    section.hidden = entries.length === 0;
    section.querySelector('[data-batch-section-count]').textContent = entries.length;
    list.replaceChildren(...entries.map(describe));
  }

  function label(number, title) {
    return `${number} · ${title}`;
  }

  function render(data) {
    rows = data.candidates.map(candidate => {
      const element = rowTemplate.content.firstElementChild.cloneNode(true);
      const checkbox = element.querySelector('input');
      checkbox.addEventListener('change', updateControls);
      element.querySelector('[data-batch-episode]').textContent = label(candidate.number, candidate.title);
      element.querySelector('[data-batch-video]').textContent = candidate.video.path;
      const subtitle = element.querySelector('[data-batch-subtitle]');
      if (candidate.subtitle) {
        subtitle.hidden = false;
        subtitle.textContent = candidate.subtitle.path;
      }
      return {candidate, element, checkbox, progress: element.querySelector('progress'), result: element.querySelector('[data-batch-result]')};
    });
    candidateList.replaceChildren(...rows.map(row => row.element));
    root.querySelector('[data-batch-count]').textContent = rows.length;
    shortList('issues', data.issues, issue => {
      const item = document.createElement('li');
      const message = document.createElement('small');
      item.textContent = issue.path;
      message.textContent = issue.reason;
      item.append(message);
      return item;
    });
    shortList('missing', data.missing, episode => {
      const item = document.createElement('li');
      item.textContent = label(episode.number, episode.title);
      return item;
    });
    results.hidden = false;
    status.textContent = rows.length ? root.dataset.reviewReady : root.dataset.noCandidates;
  }

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (reviewButton.disabled) return;
    resetReview();
    busy = true;
    updateControls();
    status.textContent = root.dataset.reviewing;
    try {
      const response = await fetch(root.dataset.url + '?action=review', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf, 'Accept': 'application/json'},
        body: JSON.stringify({
          movie: movie.value, season: seasonField.hidden ? '' : season.value, language: language?.value || '',
          files: files.map(file => ({path: file.webkitRelativePath || file.name, size: file.size})),
        }),
      });
      const data = await response.json();
      if (!response.ok) status.textContent = data.message || root.dataset.requestError;
      else render(data);
    } catch {
      status.textContent = root.dataset.requestError;
    } finally {
      busy = false;
      updateControls();
    }
  });

  function upload(row) {
    const {candidate, progress} = row;
    const body = new FormData();
    body.append('review', candidate.review);
    body.append('source', files[candidate.video.index]);
    if (candidate.subtitle) body.append('batch_subtitle', files[candidate.subtitle.index]);
    return new Promise(resolve => {
      const request = new XMLHttpRequest();
      request.open('POST', root.dataset.url + '?action=queue');
      request.setRequestHeader('X-CSRFToken', csrf);
      request.setRequestHeader('Accept', 'application/json');
      request.responseType = 'json';
      request.upload.onprogress = event => {
        if (event.lengthComputable) progress.value = 100 * event.loaded / event.total;
      };
      request.onload = () => resolve({ok: request.status === 200 && Boolean(request.response?.episode),
        message: request.response?.message, unauthorized: request.status === 403 || (request.status === 200 && !request.response)});
      request.onerror = () => resolve({ok: false});
      request.send(body);
    });
  }

  queueButton.addEventListener('click', async () => {
    if (queueButton.disabled) return;
    const selected = rows.filter(row => row.checkbox.checked && !row.checkbox.disabled);
    busy = true;
    updateControls();
    status.textContent = root.dataset.uploading;
    let unauthorized = false;
    try {
      for (const row of selected) {
        row.progress.hidden = false;
        row.progress.removeAttribute('value');
        row.result.textContent = root.dataset.uploading;
        const result = await upload(row);
        row.progress.hidden = true;
        row.element.dataset.state = result.ok ? 'queued' : 'failed';
        row.result.textContent = result.message || root.dataset.requestError;
        if (result.ok) {
          row.checkbox.checked = false;
          queueLink.hidden = false;
        }
        if (result.unauthorized) {
          unauthorized = true;
          break;
        }
      }
    } finally {
      busy = false;
      status.textContent = unauthorized ? root.dataset.requestError : root.dataset.finished;
      updateControls();
    }
  });
})();
