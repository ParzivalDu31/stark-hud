#!/usr/bin/env bash
# Installe l'environnement Python et telecharge le modele MediaPipe.
set -e
cd "$(dirname "$0")"
PY=""
for c in python3.12 python3.11 python3.10 python3.9; do
  if command -v "$c" >/dev/null 2>&1; then PY="$(command -v "$c")"; break; fi
done
if [ -z "$PY" ] && [ -x /opt/homebrew/opt/python@3.11/bin/python3.11 ]; then PY=/opt/homebrew/opt/python@3.11/bin/python3.11; fi
if [ -z "$PY" ]; then
  echo "MediaPipe exige Python 3.9 a 3.12. Installe-le avec : brew install python@3.11"
  exit 1
fi
echo "Python : $PY ($("$PY" --version))"
"$PY" -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/pip install -r requirements.txt
if [ ! -f hand_landmarker.task ]; then
  echo "Telechargement du modele MediaPipe..."
  curl -L --fail -o hand_landmarker.task \
    "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
fi
echo "Termine. Lance : ./run.sh   (autorise Camera + Accessibilite pour ton terminal, voir README)"
