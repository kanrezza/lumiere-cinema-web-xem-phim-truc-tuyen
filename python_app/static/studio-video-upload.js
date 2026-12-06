(() => {
  const form = document.getElementById('episode_form')
  const panel = form?.querySelector('[data-video-upload]')
  const source = form?.querySelector('input[type="file"][name="source"]')
  if (!form || !panel || !source || typeof XMLHttpRequest !== 'function') return

  const progress = panel.querySelector('[data-upload-progress]')
  const percent = panel.querySelector('[data-upload-percent]')
  const status = panel.querySelector('[data-upload-status]')
  const cancel = panel.querySelector('[data-upload-cancel]')
  const meter = panel.querySelector('.studio-video-upload-meter')
  const errors = panel.querySelector('[data-upload-errors]')
  let active

  cancel.addEventListener('click', () => {
    if (!cancel.disabled) active?.abort()
  })

  form.addEventListener('submit', event => {
    if (active) {
      event.preventDefault()
      return
    }
    if (!source.files?.length) return

    const target = new URL(form.action, window.location.href)
    if (target.origin !== window.location.origin) return

    event.preventDefault()
    const data = new FormData(form)
    if (event.submitter?.name) data.append(event.submitter.name, event.submitter.value)
    const submitButtons = [...form.querySelectorAll('input[type="submit"], button[type="submit"]')]
      .filter(button => !button.disabled)
    submitButtons.forEach(button => { button.disabled = true })
    panel.hidden = false
    meter.hidden = false
    errors.hidden = true
    errors.replaceChildren()
    cancel.disabled = false
    progress.value = 0
    percent.textContent = '0%'
    status.textContent = panel.dataset.sending

    const xhr = new XMLHttpRequest()
    active = xhr
    function finish(message, validation = []) {
      active = undefined
      submitButtons.forEach(button => { button.disabled = false })
      cancel.disabled = true
      meter.hidden = true
      status.textContent = message
      for (const {label, message: error} of validation) {
        const li = document.createElement('li')
        li.textContent = label ? `${label}: ${error}` : error
        errors.append(li)
      }
      errors.hidden = !errors.childElementCount
    }

    xhr.upload.addEventListener('progress', event => {
      if (!event.lengthComputable || event.total <= 0) {
        progress.removeAttribute('value')
        percent.textContent = ''
        return
      }
      const value = Math.min(99, Math.round(event.loaded / event.total * 100))
      progress.value = value
      percent.textContent = `${value}%`
    })
    xhr.upload.addEventListener('load', () => {
      status.textContent = panel.dataset.saving
      progress.removeAttribute('value')
      percent.textContent = ''
      cancel.disabled = true
    })
    xhr.addEventListener('abort', () => finish(panel.dataset.aborted))
    xhr.addEventListener('error', () => finish(panel.dataset.uncertain))
    xhr.addEventListener('load', () => {
      if (xhr.status === 422 && Array.isArray(xhr.response?.errors)) {
        finish(panel.dataset.invalid, xhr.response.errors)
        return
      }
      if (xhr.status === 413) {
        finish(panel.dataset.tooLarge)
        return
      }
      if (xhr.status === 403 || xhr.status === 401 || (xhr.status === 200 && !xhr.response)) {
        finish(panel.dataset.denied)
        return
      }
      if (xhr.status === 200 && typeof xhr.response?.redirect === 'string') {
        try {
          const destination = new URL(xhr.response.redirect, window.location.origin)
          if (destination.origin === window.location.origin) {
            window.location.assign(destination.href)
            return
          }
        } catch {
          // Treat a malformed redirect as an unconfirmed save.
        }
      }
      finish(panel.dataset.uncertain)
    })
    try {
      xhr.open('POST', target.href)
      xhr.responseType = 'json'
      xhr.setRequestHeader('Accept', 'application/json')
      xhr.setRequestHeader('X-Lumiere-Video-Upload', '1')
      xhr.send(data)
    } catch {
      finish(panel.dataset.uncertain)
    }
  })
})()
