# Add-on files beside mux's models (LoRAs, encoders, upscalers): deploy/must-haves.sh and deploy/nice-to-haves.sh.
# Sourced after deploy/h3/lib.sh and h3_setup, not run. Reads a pins file (deploy/addons/*.pins: what each line means is
# at the top of must.pins), and for each folder: the gate checked first, then the download to the external drive
# (h3_fetch, or Civitai's API), every file checked (SHA-256, or its git blob id for small files), and the folder
# registered with cold storage under the model that uses it (kept across that model's own deploys: folders-extra).
# Tokens (the Hub's, Civitai's) go to curl on its standard input (`-K -`), never in a command line, and are never printed.

ADDON_GATED=""      # "repo" lines whose gate this Mac's Hub account has not accepted
ADDON_MODELS=""     # models whose folder list changed

# hub_curl ARGS…: curl with this Mac's Hugging Face token (HF_TOKEN, else the Hub CLI's saved token) as a header read
# from standard input; without a token, a plain curl
hub_curl() {
  tok=${HF_TOKEN:-}
  [ -n "$tok" ] || tok=$(cat "${HF_HOME:-$HOME/.cache/huggingface}/token" 2>/dev/null || true)
  if [ -n "$tok" ]; then
    printf 'header = "Authorization: Bearer %s"\n' "$tok" | curl -sfL -K - "$@"
  else
    curl -sfL "$@"
  fi
  rc=$?; tok=""; return $rc
}

# addon_hub_sha REPO REV PATH: the file's SHA-256 as the Hub records it at REV (its LFS id), read with this Mac's token.
# A gated repo shows it only to an account that accepted the gate: prints nothing and returns 3 when it is closed.
addon_hub_sha() {
  out=$(hub_curl -X POST --data-urlencode "paths=$3" "https://huggingface.co/api/models/$1/paths-info/$2") || return 3
  printf '%s' "$out" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{const j=JSON.parse(s);const o=(j[0]&&j[0].lfs&&j[0].lfs.oid)||"";if(!/^[0-9a-f]{64}$/.test(o))process.exit(3);console.log(o)})'
}

# addon_lines PINS [MODEL…]: the pins file without comments, only the named models' lines when any are named
addon_lines() {
  pins=$1; shift
  grep -v '^[[:space:]]*#' "$pins" | grep -v '^[[:space:]]*$' | while read -r model folder kind repo rev path check; do
    if [ $# -gt 0 ]; then case " $* " in *" $model "*) ;; *) continue ;; esac; fi
    echo "$model $folder $kind $repo $rev $path $check"
  done
}

# addon_gates PINS [MODEL…]: every gated ("hub") file's SHA-256 read now, before any download; a closed gate is
# remembered in ADDON_GATED. Writes the resolved lines to $ADDON_RESOLVED.
addon_gates() {
  ADDON_RESOLVED=$(mktemp "${TMPDIR:-/tmp}/mux-addons.XXXXXX")
  addon_lines "$@" | while read -r model folder kind repo rev path check; do
    if [ "$check" = hub ]; then
      if sha=$(addon_hub_sha "$repo" "$rev" "$path"); then check=$sha; else echo "GATED $repo"; continue; fi
    fi
    echo "$model $folder $kind $repo $rev $path $check"
  done > "$ADDON_RESOLVED"
  ADDON_GATED=$(grep '^GATED ' "$ADDON_RESOLVED" | cut -d' ' -f2 | sort -u | tr '\n' ' ')
  sed -i '' '/^GATED /d' "$ADDON_RESOLVED" 2>/dev/null || sed -i '/^GATED /d' "$ADDON_RESOLVED"
}

addon_say_gated() {
  [ -n "$ADDON_GATED" ] || return 0
  echo "✗ gated on the Hub, and this Mac's account (the one \`hf auth whoami\` names) has not accepted them. Owner: open"
  echo "  each with that account and click \"Agree and Access\" (Lightricks' gate shares the account's contact details with"
  echo "  Lightricks, who may use them for marketing; opt out at dpo@ltx.io), then run this again:"
  for r in $ADDON_GATED; do echo "    https://huggingface.co/$r"; done
}

# addon_civitai_get VERSION FILE_ID DEST: one file from Civitai's API, resumed, with CIVITAI_TOKEN (~/.mux/civitai.env)
# as a header on standard input
addon_civitai_get() {
  tok=${CIVITAI_TOKEN:-}
  # shellcheck disable=SC1091
  [ -n "$tok" ] || { [ -f "$MUX_HOME/civitai.env" ] && tok=$(. "$MUX_HOME/civitai.env" && printf '%s' "${CIVITAI_TOKEN:-}"); }
  [ -n "$tok" ] || { tok=""; echo "✗ Civitai needs a token for downloads: put CIVITAI_TOKEN=… in ~/.mux/civitai.env (civitai.com → Account → API keys)"; return 1; }
  printf 'header = "Authorization: Bearer %s"\n' "$tok" | curl -sfL -K - -C - -o "$3" "https://civitai.com/api/download/models/$1?fileId=$2"
  rc=$?; tok=""; return $rc
}

# addon_install: every folder in $ADDON_RESOLVED downloaded to the drive, checked, and registered
addon_install() {
  for key in $(cut -d' ' -f1-5 "$ADDON_RESOLVED" | tr ' ' '|' | sort -u); do
    model=$(echo "$key" | cut -d'|' -f1); folder=$(echo "$key" | cut -d'|' -f2); kind=$(echo "$key" | cut -d'|' -f3)
    repo=$(echo "$key" | cut -d'|' -f4); rev=$(echo "$key" | cut -d'|' -f5)
    lines=$(grep "^$model $folder $kind $repo $rev " "$ADDON_RESOLVED")
    files=$(printf '%s\n' "$lines" | cut -d' ' -f6)
    echo "→ $folder ($model): $repo @ $(printf '%.8s' "$rev")"
    if [ "$kind" = hf ]; then
      # shellcheck disable=SC2086
      h3_fetch "$repo" "$rev" "$M/$folder" $files || { echo "✗ download of $repo failed"; return 1; }
    else
      if [ -z "${CIVITAI_TOKEN:-}" ] && ! grep -q '^CIVITAI_TOKEN=.' "$MUX_HOME/civitai.env" 2>/dev/null; then
        echo "  waits for CIVITAI_TOKEN in ~/.mux/civitai.env (civitai.com → Account → API keys); the rest goes on"
        ADDON_WAITING="${ADDON_WAITING:-}$folder "; continue
      fi
      if [ -d "$M/$folder" ]; then FETCHED="$M/$folder"; else
        drive_online || { echo "✗ the external drive ($DRIVE) is not connected: every download goes to it"; return 1; }
        FETCHED="$COLD/$folder"
      fi
      mkdir -p "$FETCHED"
      for f in $files; do
        sha=$(printf '%s\n' "$lines" | awk -v f="$f" '$6 == f { print tolower($7) }')
        [ -f "$FETCHED/$f" ] && [ "$(shasum -a 256 "$FETCHED/$f" | cut -c1-64)" = "$sha" ] && continue
        echo "  Civitai model version $repo → $FETCHED/$f"
        addon_civitai_get "$repo" "$rev" "$FETCHED/$f" || { echo "✗ Civitai download of $f failed (run again to resume)"; return 1; }
      done
    fi
    sums="$FETCHED/.mux-sums"
    : > "$sums.tmp"
    printf '%s\n' "$lines" | while read -r _m _fo _k _r _v path check; do
      case "$check" in
        git:*)
          got=$(git hash-object "$FETCHED/$path" 2>/dev/null || echo none)
          [ "$got" = "${check#git:}" ] || { echo "✗ $path is not the pinned file (git $got, pinned ${check#git:}): delete it and run again"; exit 1; } ;;
        *) printf '%s  %s\n' "$(echo "$check" | tr 'A-F' 'a-f')" "$path" >> "$sums.tmp" ;;
      esac
    done || return 1
    mv "$sums.tmp" "$sums"
    if [ -s "$sums" ]; then h3_sha_check "$FETCHED" "$sums" || return 1; fi
    mkdir -p "$MUX_HOME/folders-extra"
    grep -qxF "$M/$folder" "$MUX_HOME/folders-extra/$model" 2>/dev/null || echo "$M/$folder" >> "$MUX_HOME/folders-extra/$model"
    case " $ADDON_MODELS " in *" $model "*) ;; *) ADDON_MODELS="$ADDON_MODELS $model" ;; esac
  done
}

# addon_register: each changed model's folders told to cold storage: the ones it had, plus its add-ons (h3_folders
# merges folders-extra). The add-on folders start as "external" (on the drive) and come in on the model's next use.
addon_register() {
  for model in $ADDON_MODELS; do
    # shellcheck disable=SC2046
    h3_folders "$model" $(api GET /storage | js 'for (const f of j.folders.filter(f=>f.models.includes("'"$model"'"))) console.log(f.path)')
  done
}

# addon_idle_restart LABEL PORT: restart a launchd server only when it has no job queued or running (a busy one is left
# as it is, and says so: the new setting then takes effect on its next restart)
addon_idle_restart() {
  label=$1 port=$2
  launchctl print "gui/$(id -u)/$label" >/dev/null 2>&1 || { echo "  $label is not installed here: nothing to restart"; return 0; }
  busy=$(curl -sf "http://127.0.0.1:$port/v1/models" | js 'console.log(j.data.some(m=>m.busy||m.queued>0||m.running)?1:0)' 2>/dev/null || echo 0)
  if [ "$busy" = 1 ]; then echo "  $label is busy: not restarted (run this again later)"; return 0; fi
  launchctl kickstart -k "gui/$(id -u)/$label" && echo "  $label restarted (idle)"
}

# addon_plist_env PLIST KEY VALUE: set one environment variable in a launchd plist (added or replaced)
addon_plist_env() {
  [ -f "$1" ] || return 0
  /usr/libexec/PlistBuddy -c "Set :EnvironmentVariables:$2 $3" "$1" 2>/dev/null || /usr/libexec/PlistBuddy -c "Add :EnvironmentVariables:$2 string $3" "$1"
}
