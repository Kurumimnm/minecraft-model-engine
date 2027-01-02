#!/bin/bash
# Double-click this file on a Mac, or run it in a terminal: ./studio.command
here="$(cd "$(dirname "$0")" && pwd)"
stop() {
  echo "$1"
  [ -n "$MODEL_FACTORY_NO_PAUSE" ] || read -r -p "Enterを押すと終わります。 "
  exit 1
}
ready() { "$1" -c 'import sys, scipy, PIL, yaml, jsonschema, soundfile; from model_factory import machine, studio; sys.exit(not machine.describe()["can_generate"])' >/dev/null 2>&1; }
find_python() {  # $1: the test it has to pass
  for p in python3.13 /opt/homebrew/bin/python3.13 /usr/local/bin/python3.13 /Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13 python3 python3.14 python3.12 python3.11 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    if "$p" -c "import sys; sys.exit(not ($1))" >/dev/null 2>&1; then echo "$p"; return; fi
  done
}
py=""
for v in .venv .venv-studio; do
  [ -x "$here/$v/bin/python" ] || continue
  ready "$here/$v/bin/python" || { echo "新しく必要になったものを入れています。"; "$here/$v/bin/python" -m pip install --disable-pip-version-check -q -e "$here/tools/model_factory" >/dev/null 2>&1; }
  if ready "$here/$v/bin/python"; then py="$here/$v/bin/python"; break; fi
done
if [ -z "$py" ]; then
  echo "初回の準備をしています。5分ほどかかります（ネット接続が必要です）。"
  py="$here/.venv-studio/bin/python"
  found="$(find_python 'sys.version_info[:2] == (3, 13)')"      # the bpy module exists for 3.13 only
  [ -n "$found" ] || found="$(find_python 'sys.version_info >= (3, 11)')"
  [ -n "$found" ] || stop "Python 3.13が必要です。https://www.python.org/downloads/macos/ から入れて、もう一度開いてください。"
  [ -x "$py" ] || "$found" -m venv "$here/.venv-studio" || stop "$here/.venv-studio を作れませんでした。上の表示を確かめてください。"
  "$py" -m pip install --disable-pip-version-check -q -e "$here/tools/model_factory" || stop "必要なものを入れられませんでした。ネット接続と上の表示を確かめてください。"
  ready "$py" || "$py" -m pip install --disable-pip-version-check -q bpy
  ready "$py" || stop "造形に使うBlenderを用意できませんでした。https://www.blender.org/download/ からBlenderを入れるか、Python 3.13を入れて $here/.venv-studio を消してから、もう一度開いてください。"
fi
"$py" -m model_factory studio "$@"
code=$?
[ "$code" = 0 ] || [ -n "$MODEL_FACTORY_NO_PAUSE" ] || read -r -p "Enterを押すと終わります。 "
exit $code
