#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi
local_imdb_pid=''
local_web_pid=''
local_video_pid=''
local_cleanup() {
  trap - EXIT INT TERM
  # Each direct child owns a separate session, including Django's autoreloader
  # child. Signal only those groups; a pre-existing worker is never included.
  for local_child in "$local_imdb_pid" "$local_web_pid" "$local_video_pid"; do
    if [[ -n "$local_child" ]]; then
      # The wrapper can be interrupted before the child has called setsid().
      # Signal its PID first, then its group to include any spawned children.
      kill -TERM "$local_child" 2>/dev/null || true
      kill -TERM -- "-$local_child" 2>/dev/null || true
    fi
  done
  # Let the worker release its lifetime lock before another launcher starts.
  # An in-flight source download finishes within its bounded timeout.
  for local_child in "$local_imdb_pid" "$local_web_pid" "$local_video_pid"; do
    if [[ -n "$local_child" ]]; then
      wait "$local_child" 2>/dev/null || true
    fi
  done
}
trap local_cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if .venv/bin/python -c 'from django.conf import settings; import os; os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings"); raise SystemExit(0 if settings.IMDB_SYNC_ENABLED else 1)'; then
  mkdir -p reports
  .venv/bin/python -c 'import os,sys; os.setsid(); os.execv(sys.executable, [sys.executable, *sys.argv[1:]])' manage.py sync_imdb_ratings --watch >> reports/imdb-worker.log 2>&1 &
  local_imdb_pid=$!
fi
if [[ "${LUMIERE_LOCAL_VIDEO_WORKER:-1}" == 1 ]] && command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null; then
  mkdir -p reports
  .venv/bin/python -c 'import os,sys; os.setsid(); os.execv(sys.executable, [sys.executable, *sys.argv[1:]])' manage.py process_videos --watch >> reports/video-worker.log 2>&1 &
  local_video_pid=$!
fi
.venv/bin/python -c 'import os,sys; os.setsid(); os.execv(sys.executable, [sys.executable, *sys.argv[1:]])' manage.py runserver 127.0.0.1:8000 &
local_web_pid=$!
wait "$local_web_pid"
