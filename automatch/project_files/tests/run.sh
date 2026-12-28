#!/bin/sh
# Checks automatch on made-up sample data: no profile, resume, ollama or network
# needed, and nothing of yours is read or changed. The scoring tests run inside
# the app's own Docker image, with the code as it is on disk right now; the
# tests named test_host_* run on this computer, as the wizard and the login
# helper do. All of them run at the same time.
#
#   sh tests/run.sh
cd "$(dirname "$0")/.." || exit 1
IMAGE="${AUTOMATCH_TEST_IMAGE:-automatch-bot}"
logs=$(mktemp -d)
for t in tests/test_*.py; do
  n=$(basename "$t" .py)
  case "$n" in
    test_host_window)          # opens windows: only on a virtual screen
      if command -v xvfb-run >/dev/null; then
        (PYTHONDONTWRITEBYTECODE=1 xvfb-run -a python3 "$t" >"$logs/$n" 2>&1; echo $? >"$logs/$n.rc") &
      else
        echo "skip  $n: install xvfb to run it"
      fi ;;
    test_host_*) (PYTHONDONTWRITEBYTECODE=1 python3 "$t" >"$logs/$n" 2>&1; echo $? >"$logs/$n.rc") & ;;
    *) (docker run --rm --network none --user "$(id -u):$(id -g)" -e HOME=/tmp \
          -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD:/app:ro" \
          --entrypoint python "$IMAGE" "/app/$t" >"$logs/$n" 2>&1; echo $? >"$logs/$n.rc") & ;;
  esac
done
wait
fail=0
for rc in "$logs"/*.rc; do
  n=$(basename "$rc" .rc)
  if [ "$(cat "$rc")" = 0 ]; then
    echo "ok    $n: $(grep -c '^  ok ' "$logs/$n") checks"
  else
    fail=1; echo "FAIL  $n"; grep -v '^\[time\]' "$logs/$n" | tail -40
  fi
done
rm -rf "$logs"
exit $fail
