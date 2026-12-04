# Force UTF-8 so xterm/agent do not show "a with a hat" mojibake for dashes/ellipsis
export LANG="${LANG:-C.UTF-8}"
export LC_ALL="${LC_ALL:-C.UTF-8}"
export PYTHONIOENCODING="${PYTHONIOENCODING:-utf-8}"
