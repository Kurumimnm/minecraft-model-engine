#!/bin/bash
# Double-click this file on a Mac, or run it in a terminal: ./convert-model.command model.glb
here="$(cd "$(dirname "$0")" && pwd)"
# paths given on the command line are relative to where the person is, so stay there
py="$here/.venv/bin/python"
stop() {
  echo "$1"
  [ -n "$MODEL_FACTORY_NO_PAUSE" ] || read -r -p "Press Enter to close. "
  exit 1
}
if [ ! -x "$py" ]; then
  found=""
  for p in python3 python3.14 python3.13 python3.12 python3.11 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    if "$p" -c 'import sys; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1; then found="$p"; break; fi
  done
  [ -n "$found" ] || stop "Python 3.11 or newer is needed. Get it from https://www.python.org/downloads/ and run this again."
  echo "First run: preparing the converter. This takes a few minutes and needs the internet."
  "$found" -m venv "$here/.venv" || stop "Could not create $here/.venv"
fi
if ! "$py" -c 'import model_factory, scipy, PIL, yaml, jsonschema' >/dev/null 2>&1; then
  "$py" -m pip install --disable-pip-version-check -q -e "$here/tools/model_factory" || stop "Could not install the converter."
fi
"$py" -m model_factory make --ask "$@"
code=$?
[ -n "$MODEL_FACTORY_NO_PAUSE" ] || read -r -p "Press Enter to close. "
exit $code
