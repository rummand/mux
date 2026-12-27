# mere.run (sawfwair/mere-run, Apache-2.0: native Swift/MLX inference) built from a pinned commit for mux's H3 routes
# (video-h3-base, video-h3-v3). Sourced after deploy/h3/lib.sh's h3_setup. Needs Xcode (with its Metal toolchain),
# Git LFS and Python 3 — mere.run's own prerequisites (its docs/getting-started.md, "Build the package").
MERE_REPO=https://github.com/sawfwair/mere-run.git
MERE_REV=8fbe433ebcb1b825ecc94e45af52e1b8602b8dc3   # 2026-12, mere.run 1.1.0+ (#754)
MERE_SRC="$MUX_HOME/src/mere-run"
MERE_HOME="$MUX_HOME/mere-run"
MERE="$MERE_HOME/bin/mere.run"
MERE_MODELS="$MERE_HOME/models"   # mere.run's own model store: mux never pulls into it (the weights are passed by path)
# mux's one change to mere.run's source (MERE_PATCH names it in the build stamp): MiniMax-H3's config check accepts 1 to
# 50 blocks, not exactly 50, so the pruned H3-Tiny 17B (42 blocks, video-h3-tiny) loads. Every other dimension check,
# the 14336-wide FFN of the fused kernels included, stays. A 50-block model runs exactly as before.
MERE_PATCH=p1-layers
mere_patch() {
  f="$MERE_SRC/Sources/MereRunH3Model/MiniMaxH3Configuration.swift"
  grep -q 'num_layers must be 1 to 50' "$f" && return 0
  grep -q 'if layerCount != 50 { issues.append("num_layers must be 50") }' "$f" || { echo "✗ mere.run's H3 config check moved: update mere_patch in deploy/h3/mere-run.sh"; exit 1; }
  sed -i '' 's/if layerCount != 50 { issues.append("num_layers must be 50") }/if layerCount < 1 || layerCount > 50 { issues.append("num_layers must be 1 to 50") }/' "$f"
  grep -q 'num_layers must be 1 to 50' "$f" || { echo "✗ mere_patch did not apply"; exit 1; }
  echo "  patched: MiniMax-H3 config accepts 1 to 50 blocks ($MERE_PATCH)"
}

# mere_watch <what> <command…>: run it in mere.run's source tree, its output appended to $LOG; print a line every 5 min
# with the log's newest line; kill it (its whole process group) if the log has not grown for MERE_QUIET_MIN (15) minutes.
mere_watch() {
  local what=$1; shift
  set -m   # the step gets a process group of its own, so a stop reaches swift's and clang's children too
  ( cd "$MERE_SRC" && exec "$@" ) >> "$LOG" 2>&1 &
  local pid=$! quiet=0 last size t=0 holder
  set +m
  last=$(wc -c < "$LOG")
  while kill -0 "$pid" 2>/dev/null; do
    sleep 30; t=$((t + 30)); size=$(wc -c < "$LOG")
    if [ "$size" = "$last" ]; then quiet=$((quiet + 30)); else quiet=0; last=$size; fi
    # a lock wait grows the log, so the quiet stop never fires: stop the lock's holder if it isn't this step's
    if [ $((t % 120)) -eq 0 ]; then
      holder="$(tail -n 3 "$LOG" | grep -o 'Another instance of SwiftPM (PID: [0-9]*)' | grep -o '[0-9]*' | tail -1)"
      if [ -n "$holder" ] && [ "$(ps -o pgid= -p "$holder" 2>/dev/null | tr -d ' ')" != "$pid" ]; then
        echo "  $what: SwiftPM pid $holder from an earlier run holds the lock, stopping it"
        kill -TERM "$holder" 2>/dev/null || true; sleep 5; kill -KILL "$holder" 2>/dev/null || true
      fi
    fi
    [ $((t % 300)) -eq 0 ] && echo "  $what: $((t / 60)) min · $(tail -n 1 "$LOG" | cut -c1-110)"
    if [ $quiet -ge $(( ${MERE_QUIET_MIN:-15} * 60 )) ]; then
      echo "  ✗ $what: nothing new in the log for ${MERE_QUIET_MIN:-15} min, stopping it"
      kill -TERM -- "-$pid" 2>/dev/null || true; sleep 5; kill -KILL -- "-$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true; return 1
    fi
  done
  wait "$pid"
}

# mere_clear_stale: stop SwiftPM processes left in mere.run's tree by an earlier run that was cancelled (2026-12-25: a
# swift-package from the cancelled hung install kept .build locked, and the next run waited on "Another instance of
# SwiftPM (PID: …)"). The ops MCP runs one job at a time, so any SwiftPM working in $MERE_SRC now is a leftover.
mere_clear_stale() {
  local pids="" p cwd
  pids="$(pgrep -f "$MERE_SRC" 2>/dev/null || true)"
  for p in $(pgrep -x swift-build 2>/dev/null; pgrep -x swift-package 2>/dev/null; pgrep -x swift-frontend 2>/dev/null); do
    cwd="$(lsof -a -d cwd -p "$p" -Fn 2>/dev/null | sed -n 's/^n//p' | head -1)"
    case "$cwd" in "$MERE_SRC"*) pids="$pids $p" ;; esac
  done
  [ -n "${LOG:-}" ] && [ -f "$LOG" ] && pids="$pids $(grep -o 'Another instance of SwiftPM (PID: [0-9]*)' "$LOG" | grep -o '[0-9]*' | sort -u)"
  local mine=" $$ $PPID " kill_list=""
  for p in $pids; do case "$mine" in *" $p "*) ;; *) kill -0 "$p" 2>/dev/null && kill_list="$kill_list $p" ;; esac; done
  kill_list="$(echo $kill_list | tr ' ' '\n' | sort -u | tr '\n' ' ')"
  [ -n "${kill_list// /}" ] || return 0
  echo "  stopping SwiftPM left over from an earlier run in mere.run's tree: pid $kill_list"
  kill -TERM $kill_list 2>/dev/null || true; sleep 5; kill -KILL $kill_list 2>/dev/null || true
  rm -f "$MERE_SRC/.build/.lock" 2>/dev/null || true
}

mere_build() {
  if [ -x "$MERE" ] && [ -f "$MERE_HOME/bin/.built-$MERE_REV-$MERE_PATCH" ]; then echo "  built before: $MERE"; return 0; fi
  command -v xcodebuild >/dev/null || { echo "✗ Xcode is needed to build mere.run (App Store, then: sudo xcode-select -s /Applications/Xcode.app)"; exit 1; }
  git lfs version >/dev/null 2>&1 || { echo "✗ Git LFS is needed (brew install git-lfs)"; exit 1; }
  xcodebuild -showComponent MetalToolchain >/dev/null 2>&1 || xcodebuild -downloadComponent MetalToolchain || true
  [ -d "$MERE_SRC/.git" ] || git clone -q "$MERE_REPO" "$MERE_SRC"
  if [ "$(git -C "$MERE_SRC" rev-parse HEAD)" != "$MERE_REV" ]; then git -C "$MERE_SRC" checkout -q -- Sources; git -C "$MERE_SRC" fetch -q origin; git -C "$MERE_SRC" checkout -q "$MERE_REV"; fi
  mere_patch
  git -C "$MERE_SRC" lfs install --local >/dev/null && git -C "$MERE_SRC" lfs pull
  mkdir -p "$MERE_HOME/bin" "$MERE_MODELS"
  LOG="$MUX_HOME/logs/mere-run-build.log"; : > "$LOG"
  # SwiftPM finds Metal through Xcode's toolchain list (as mere.run's scripts/check.sh sets it up)
  if metal_component="$(xcodebuild -showComponent MetalToolchain -json 2>/dev/null)" &&
     metal_dir="$(printf '%s' "$metal_component" | plutil -extract toolchainSearchPath raw -o - -)" &&
     metal_id="$(printf '%s' "$metal_component" | plutil -extract toolchainIdentifier raw -o - -)"; then
    export EXTERNAL_TOOLCHAINS_DIR="$metal_dir"
    export TOOLCHAINS="$metal_id,${TOOLCHAINS:-com.apple.dt.toolchain.XcodeDefault}"
  fi
  # A package download can hang for hours without an error (2026-12-25: onnxruntime's xcframework zip, 2 h 17 min):
  # resolve the packages first, up to 3 tries, and stop any step whose log has been quiet for MERE_QUIET_MIN minutes.
  echo "  resolving mere.run's packages → $LOG"
  mere_clear_stale
  local try=1
  until mere_watch "resolve" swift package --package-path "$MERE_SRC" resolve; do
    [ $try -lt 3 ] || { echo "✗ mere.run's packages did not resolve in 3 tries: ./deploy/log-tail.sh mere-run-build"; tail -15 "$LOG"; exit 1; }
    try=$((try + 1)); echo "  resolve try $try"; sleep 20; mere_clear_stale
  done
  echo "  building (release; the first build takes a while) → $MERE"
  mere_watch "build" env MERERUN_INSTALL_BIN_DEST="$MERE" "$MERE_SRC/scripts/install-local.sh" \
    || { echo "✗ the mere.run build failed: ./deploy/log-tail.sh mere-run-build"; tail -15 "$LOG"; exit 1; }
  "$MERE" --version >/dev/null || { echo "✗ the built mere.run does not run"; exit 1; }
  rm -f "$MERE_HOME/bin"/.built-*; touch "$MERE_HOME/bin/.built-$MERE_REV-$MERE_PATCH"
  echo "  $("$MERE" --version 2>/dev/null | head -1)"
}
