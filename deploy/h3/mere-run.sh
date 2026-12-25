# mere.run (sawfwair/mere-run, Apache-2.0: native Swift/MLX inference) built from a pinned commit for mux's H3 routes
# (video-h3-base, video-h3-v3). Sourced after deploy/h3/lib.sh's h3_setup. Needs Xcode (with its Metal toolchain),
# Git LFS and Python 3 — mere.run's own prerequisites (its docs/getting-started.md, "Build the package").
MERE_REPO=https://github.com/sawfwair/mere-run.git
MERE_REV=8fbe433ebcb1b825ecc94e45af52e1b8602b8dc3   # 2026-12, mere.run 1.1.0+ (#754)
MERE_SRC="$MUX_HOME/src/mere-run"
MERE_HOME="$MUX_HOME/mere-run"
MERE="$MERE_HOME/bin/mere.run"
MERE_MODELS="$MERE_HOME/models"   # mere.run's own model store: mux never pulls into it (the weights are passed by path)

mere_build() {
  if [ -x "$MERE" ] && [ -f "$MERE_HOME/bin/.built-$MERE_REV" ]; then echo "  built before: $MERE"; return 0; fi
  command -v xcodebuild >/dev/null || { echo "✗ Xcode is needed to build mere.run (App Store, then: sudo xcode-select -s /Applications/Xcode.app)"; exit 1; }
  git lfs version >/dev/null 2>&1 || { echo "✗ Git LFS is needed (brew install git-lfs)"; exit 1; }
  xcodebuild -showComponent MetalToolchain >/dev/null 2>&1 || xcodebuild -downloadComponent MetalToolchain || true
  [ -d "$MERE_SRC/.git" ] || git clone -q "$MERE_REPO" "$MERE_SRC"
  if [ "$(git -C "$MERE_SRC" rev-parse HEAD)" != "$MERE_REV" ]; then git -C "$MERE_SRC" fetch -q origin; git -C "$MERE_SRC" checkout -q "$MERE_REV"; fi
  git -C "$MERE_SRC" lfs install --local >/dev/null && git -C "$MERE_SRC" lfs pull
  mkdir -p "$MERE_HOME/bin" "$MERE_MODELS"
  echo "  building (release; the first build takes a while) → $MERE"
  (
    cd "$MERE_SRC"
    # SwiftPM finds Metal through Xcode's toolchain list (as mere.run's scripts/check.sh sets it up)
    if metal_component="$(xcodebuild -showComponent MetalToolchain -json 2>/dev/null)" &&
       metal_dir="$(printf '%s' "$metal_component" | plutil -extract toolchainSearchPath raw -o - -)" &&
       metal_id="$(printf '%s' "$metal_component" | plutil -extract toolchainIdentifier raw -o - -)"; then
      export EXTERNAL_TOOLCHAINS_DIR="$metal_dir"
      export TOOLCHAINS="$metal_id,${TOOLCHAINS:-com.apple.dt.toolchain.XcodeDefault}"
    fi
    MERERUN_INSTALL_BIN_DEST="$MERE" ./scripts/install-local.sh
  ) > "$MUX_HOME/logs/mere-run-build.log" 2>&1 || { echo "✗ the mere.run build failed: tail $MUX_HOME/logs/mere-run-build.log"; tail -15 "$MUX_HOME/logs/mere-run-build.log"; exit 1; }
  "$MERE" --version >/dev/null || { echo "✗ the built mere.run does not run"; exit 1; }
  rm -f "$MERE_HOME/bin"/.built-*; touch "$MERE_HOME/bin/.built-$MERE_REV"
  echo "  $("$MERE" --version 2>/dev/null | head -1)"
}
