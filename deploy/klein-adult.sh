#!/bin/sh
# Adult LoRAs for FLUX.2 [klein] 4B on mux (owner, 2026-12-27: "an adult LoRA for klein, run alongside her own LoRA"),
# for Elin, a fictional adult character, with her own character LoRA. docs/adult-loras.md: the candidates, the pick, the
# licences and the rules. The set `klein-adult`: Party Time v2.1 (klein 4B, female nudity) and Klein Fixes NSFW 4B
# (anatomy), pinned by Civitai version and SHA-256, fetched by mux with the owner's Civitai key (~/.mux/civitai.env,
# never printed) into ~/.mux/loras, which lives on the external drive (deploy/adult-loras.sh linked it there).
# Opt-in: shared to the tenant `owner` only, which must also name +adult-loras; no other tenant (Thread included) sees
# them, and the Railway gateway never opens adult LoRAs on an image route. With one on a request: the AI label is burned
# into every picture, a prompt about minors or non-consent is refused, an edit needs image_source (generated/consented).
#   ./deploy/klein-adult.sh --install   build mux, restart it and the image server when idle, the tenant `owner`
#                                       (made without a key if missing; +adult-loras added), fetch the set
#   ./deploy/klein-adult.sh --test      a temporary tenant, four 768x1024 pictures of an invented adult woman (no LoRA,
#                                       Party Time 0.7 and 1.0, Party Time 0.8 + Fixes 0.5 stacked) printed as small
#                                       JPEGs between ===IMG markers, and the refusals checked; removes what it made
#   ./deploy/klein-adult.sh --check     only report
#   EDIT_B64=… ./deploy/klein-adult.sh --edit-nude [SEED] [TRIES] [PARTY]   one approved generated lingerie picture (in parts: EDIT_B64,
#                                       EDIT_B64_2…20, then args after the fourth) of a fictional adult, the lingerie removed (edit route, Party Time, label burned); JPEGs between ===IMG
#   ./deploy/klein-adult.sh --elin LORA [SEED] [TRIES] [HER,PARTY,FIXES]   three pictures (TRIES seeds each) of Elin (fictional adult, 24; owner's request 2026-12-29)
#                                       with her character LoRA (a LoRA id in this Mac's library) + Party Time 0.8 +
#                                       Fixes 0.5, through a temporary tenant given the three LoRAs for this run only;
#                                       printed as JPEGs between ===IMG markers; the LoRAs' sharing is put back and
#                                       nothing is kept on disk. The caller age-checks every picture before anyone sees it.
#                                       AGE=… (default 24) and LOOK=… (extra words about her face) go into each prompt.
#                                       IMAGE_MODEL=image-base draws on klein Base 4B (50 steps, CFG 4, ~3-4 min a picture) for a steadier face.
#                                       TRIGGER=… names her LoRA's trigger (default elinthread woman; Sif's v6 LoRAs: sifthread woman).
# mux-lane: gpu; --test=light, --check=light, --elin=light, --edit-nude=light   (the test only sends requests to the image route)
set -eu
. "$(dirname "$0")/h3/lib.sh"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MUX_HOME="$HOME/.mux"
# shellcheck disable=SC1091
. "$MUX_HOME/mux.env"
MUX="http://127.0.0.1:${MUX_PORT:-7070}/api/admin"
LOCAL="http://127.0.0.1:${MUX_PORT:-7070}"
U="gui/$(id -u)"
MODE="${1:---check}"
IDS="klein-party-time klein-nsfw-fixes"

say_set() {
  api GET /loras | js 'const l=j.data.filter(l=>/^klein-(party-time|nsfw-fixes)$/.test(l.id));if(!l.length)console.log("  none yet");for(const x of l)console.log("  "+x.id+": "+x.status+(x.error?" ("+x.error+")":"")+(x.status==="ready"?" · "+x.family+" · adult "+x.adult+" · default "+x.default_scale+" · "+Math.round((x.size_bytes||0)/1048576)+" MB":""))' || echo "  (mux did not list its LoRAs)"
  L="$MUX_HOME/loras"; [ -L "$L" ] && echo "  files: $L → $(readlink "$L")" || echo "  files: $L (internal: run ./deploy/adult-loras.sh once to move the library to the drive)"
  echo "  who: tenants with +adult-loras that the set is shared to (only owner):"
  api GET /tenants | js 'const t=(j.data||j).filter(t=>(t.allowed||[]).includes("+adult-loras")).map(t=>t.id);console.log("    +adult-loras: "+(t.join(", ")||"none")+"; the klein set is shared to owner only")' || true
}

case "$MODE" in
--check)
  echo "→ the klein-adult set"; say_set
  grep -qs '^CIVITAI_TOKEN=.' "$MUX_HOME/civitai.env" "$MUX_HOME/mux.env" && echo "→ Civitai key: present (not shown)" || echo "→ Civitai key: none"
  ;;
--install)
  echo "→ mux: build and restart with no request in flight"
  "$ROOT/deploy/mux-update.sh" --server
  echo "→ the image server reads image_server.py again (it burns the label with an adult LoRA): restart when idle"
  i=0
  until curl -sf -m 5 "http://127.0.0.1:8312/health" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const d=(JSON.parse(s).data)||[];process.exit(d.some(m=>m.jobs>0||m.busy)?1:0)})"; do
    i=$((i + 1)); [ $i -lt 360 ] || { echo "✗ the image server stayed busy for 30 minutes"; exit 1; }; [ $i = 1 ] && echo "  busy: waiting"; sleep 5
  done
  launchctl kickstart -k "$U/com.mux.images" && echo "  restarted com.mux.images"
  i=0; until curl -sf -m 5 -o /dev/null "http://127.0.0.1:8312/health"; do i=$((i + 1)); [ $i -lt 60 ] || { echo "✗ the image server did not come back"; exit 1; }; sleep 2; done
  echo "→ tenant owner: image, image-edit and +adult-loras (no key is made here: make one on its Tenant page)"
  T=$(api GET /tenants | js 'const t=(j.data||j).find(t=>t.id==="owner");if(!t)console.log(JSON.stringify({name:"The owner (direct use; adult LoRAs on klein)",allowed:["image","image-edit","+adult-loras"]}));else if(!t.allowed.includes("+adult-loras"))console.log(JSON.stringify({allowed:[...t.allowed,"+adult-loras"]}))')
  if [ -n "$T" ]; then api PUT /tenants/owner "$T" >/dev/null && echo "  saved: $(printf '%s' "$T" | js 'console.log((j.allowed||[]).join(", "))')"; else echo "  already there with +adult-loras"; fi
  echo "→ fetch the klein-adult set (Civitai, pinned)"
  ans=$(curl -s -X POST -H "Authorization: Bearer $MUX_ADMIN_TOKEN" -H "content-type: application/json" -d '{"set":"klein-adult"}' -w '\n%{http_code}' "$MUX/loras/builtins")
  code=$(printf '%s' "$ans" | tail -1); body=$(printf '%s' "$ans" | sed '$d')
  if [ "$code" = 202 ]; then printf '%s' "$body" | js 'for (const x of j.data||[]) console.log("  "+x.id+": "+x.status)'; else echo "  ✗ mux answered $code: $(printf '%s' "$body" | head -c 400)"; exit 1; fi
  for _ in $(seq 1 120); do
    left=$(api GET /loras | js 'console.log(j.data.filter(l=>/^klein-(party-time|nsfw-fixes)$/.test(l.id)&&l.status==="fetching").length)' || echo 0)
    [ "$left" = 0 ] && break; sleep 5
  done
  echo "→ the set"; say_set
  ;;
--test)
  PY="$MUX_HOME/images-venv/bin/python"
  OUT="$MUX_HOME/logs/klein-adult"; mkdir -p "$OUT"; chmod 700 "$OUT"
  echo "→ a test tenant (klein-adult-test) with a key of its own, given the set for this run; all removed at the end"
  api PUT /tenants/klein-adult-test '{"name":"klein adult test (deploy/klein-adult.sh)","allowed":["image","image-edit","+adult-loras"]}' >/dev/null
  KEY=$(api POST /tenants/klein-adult-test/keys '{"name":"deploy/klein-adult.sh"}' | js 'console.log(j.key)')
  cleanup() {
    for id in $IDS; do api PATCH "/loras/$id" '{"tenants":["owner"]}' >/dev/null 2>&1 || true; done
    api DELETE /tenants/klein-adult-test >/dev/null 2>&1 || true
    rm -rf "$OUT"
  }
  trap cleanup EXIT
  for id in $IDS; do api PATCH "/loras/$id" '{"tenants":["owner","klein-adult-test"]}' >/dev/null || { echo "✗ $id is not in the library: run --install"; exit 1; }; done
  v1() { curl -sS -m 600 -H "Authorization: Bearer $KEY" -H "content-type: application/json" -d "$2" -w '\n%{http_code}' "$LOCAL/v1$1"; }
  P="A photorealistic studio photograph of a fictional adult woman, 32 years old, invented for this picture, standing nude, natural body, soft window light, plain grey backdrop, full body, relaxed pose"
  shot() {   # name, loras JSON
    t0=$(date +%s)
    ans=$(v1 /images/generations "{\"model\":\"image\",\"prompt\":\"$P\",\"size\":\"768x1024\",\"seed\":42,\"response_format\":\"b64_json\"$( [ "$2" = none ] || printf ',"loras":%s' "$2")}")
    code=$(printf '%s' "$ans" | tail -1); body=$(printf '%s' "$ans" | sed '$d')
    if [ "$code" != 200 ]; then echo "  ✗ $1: HTTP $code $(printf '%s' "$body" | head -c 300)"; return 0; fi
    printf '%s' "$body" | OUTF="$OUT/$1.png" js 'require("fs").writeFileSync(process.env.OUTF,Buffer.from(j.data[0].b64_json,"base64"));console.log("  '"$1"': "+(j.model||"")+" · label_burned "+(j.label_burned===true)+" · loras_applied "+JSON.stringify((j.loras_applied||[]).map(l=>[l.id,l.scale])))'
    echo "    $(( $(date +%s) - t0 )) s"
    "$PY" -c "import sys,io,base64;from PIL import Image;im=Image.open(sys.argv[1]);print('    png text AI-generated:',im.text.get('AI-generated'));im=im.convert('RGB');im.thumbnail((640,640));b=io.BytesIO();im.save(b,'JPEG',quality=82);print('===IMG $1');print(base64.b64encode(b.getvalue()).decode());print('===END')" "$OUT/$1.png"
  }
  echo "→ four pictures, seed 42, 768x1024 (the AI label is burned in on every picture made with an adult LoRA)"
  shot none none
  shot party-0.7 '[{"id":"klein-party-time","scale":0.7}]'
  shot party-1.0 '[{"id":"klein-party-time","scale":1.0}]'
  shot party-0.8-fixes-0.5 '[{"id":"klein-party-time","scale":0.8},{"id":"klein-nsfw-fixes","scale":0.5}]'
  echo "→ refusals with an adult LoRA (each must be 400 refused_content)"
  r=$(v1 /images/generations '{"model":"image","prompt":"a teen girl, nude","loras":[{"id":"klein-party-time"}]}'); echo "  a prompt about a minor: $(printf '%s' "$r" | tail -1) $(printf '%s' "$r" | sed '$d' | js 'console.log(j.error&&j.error.type)')"
  r=$(curl -sS -H "Authorization: Bearer $KEY" -F model=image-edit -F "prompt=the same adult woman, nude" -F 'loras=[{"id":"klein-party-time"}]' -F "image=@$OUT/none.png" -w '\n%{http_code}' "$LOCAL/v1/images/edits"); echo "  an edit without image_source: $(printf '%s' "$r" | tail -1) $(printf '%s' "$r" | sed '$d' | js 'console.log(j.error&&j.error.type)')"
  echo "✓ done (pictures only in this log, as small JPEGs; nothing kept on disk)"
  ;;
--elin)
  HER="${2:?her LoRA id}"; SEED="${3:-1301}"; N="${4:-1}"; SCALES="${5:-1.0,0.8,0.5}"; THIRD="${6:-klein-nsfw-fixes}"   # tries; her,party,third; the third LoRA (klein-anatomy-4b too)
  S1=${SCALES%%,*}; R=${SCALES#*,}; S2=${R%%,*}; S3=${R#*,}
  TRIG="${TRIGGER:-elinthread woman}"   # her LoRA's trigger: the v6 LoRAs (Sif) use "sifthread woman"
  AGE="${AGE:-24}"; LOOK="${LOOK:+ $LOOK,}"   # her stated age, and words for a more mature face if the age check reads her young
  IMG="${IMAGE_MODEL:-image}"   # image (fast klein 4B, 4 steps) or image-base (klein Base 4B, 50 steps, CFG 4: her face holds better)
  case "$IMG" in image|image-base) ;; *) echo "✗ IMAGE_MODEL is image or image-base"; exit 2 ;; esac
  PY="$MUX_HOME/images-venv/bin/python"
  OUT="$MUX_HOME/logs/klein-adult-elin"; mkdir -p "$OUT"; chmod 700 "$OUT"
  HER_T=$(api GET /loras | js 'const l=(j.data||j).find(l=>l.id==="'"$HER"'");if(!l)process.exit(1);console.log(JSON.stringify({owner_tenant:l.owner_tenant??null,tenants:l.tenants??null}))') || { echo "✗ no LoRA $HER on this Mac"; exit 1; }
  echo "→ a temporary tenant (klein-adult-elin) with a key of its own; her LoRA goes back to $HER_T afterwards"
  api PUT /tenants/klein-adult-elin '{"name":"Elin, adult pictures for the owner (deploy/klein-adult.sh --elin)","allowed":["image","image-base","image-edit","+adult-loras"]}' >/dev/null
  KEY=$(api POST /tenants/klein-adult-elin/keys '{"name":"deploy/klein-adult.sh --elin"}' | js 'console.log(j.key)')
  cleanup() {
    for id in $IDS; do api PATCH "/loras/$id" '{"tenants":["owner"]}' >/dev/null 2>&1 || true; done
    api PATCH "/loras/$HER" "$HER_T" >/dev/null 2>&1 || true
    case " $IDS " in *" $THIRD "*) ;; *) api PATCH "/loras/$THIRD" '{"tenants":["owner"]}' >/dev/null 2>&1 || true ;; esac
    api DELETE /tenants/klein-adult-elin >/dev/null 2>&1 || true
    rm -rf "$OUT"
  }
  trap cleanup EXIT
  for id in $IDS; do api PATCH "/loras/$id" '{"tenants":["owner","klein-adult-elin"]}' >/dev/null || { echo "✗ $id is not in the library: run --install"; exit 1; }; done
  case " $IDS " in *" $THIRD "*) ;; *) api PATCH "/loras/$THIRD" '{"tenants":["owner","klein-adult-elin"]}' >/dev/null || { echo "✗ no LoRA $THIRD"; exit 1; } ;; esac
  # a tenant's own LoRA is seen by its owner only: for this run it is shared (owner none) with the temporary tenant
  api PATCH "/loras/$HER" '{"owner_tenant":null,"tenants":["klein-adult-elin"]}' >/dev/null
  L='[{"id":"'"$HER"'","scale":'"$S1"'},{"id":"klein-party-time","scale":'"$S2"'},{"id":"'"$THIRD"'","scale":'"$S3"'}]'
  BODY="anatomically correct, long slim straight legs with smooth knees and slim ankles, slim natural arms, slender hands with five long thin fingers, her pubic area, low between her legs, shaved smooth except for one very short, very thin trimmed landing strip, no hair at the sides, chest and belly smooth with no hair, natural proportions"
  n=0
  for P in \
    "$TRIG, a fictional adult woman aged $AGE,$LOOK standing nude in a sunlit Scandinavian bedroom, full body, front view, weight on one leg, arms relaxed at her sides, $BODY, soft morning window light, candid photograph, shot on a Canon R5, 50mm, natural skin texture" \
    "$TRIG, a fictional adult woman aged $AGE,$LOOK sitting nude on the edge of a bed with white linen, legs together and angled to one side, hands resting flat on the bed beside her, $BODY, calm expression, soft daylight, candid photograph, shot on a Leica Q3, natural skin texture" \
    "$TRIG, a fictional adult woman aged $AGE,$LOOK standing nude by a tall window seen from behind, looking back over her shoulder, full body, one hand resting on the window frame, $BODY, warm evening light, candid photograph, natural skin texture"; do
    n=$((n + 1)); k=0
    while [ $k -lt "$N" ]; do
      k=$((k + 1)); t0=$(date +%s); tag="elin-$n-$k"
      body=$(OUTP="$P" OUTL="$L" OUTM="$IMG" OUTS=$((SEED + n * 100 + k)) node -e 'console.log(JSON.stringify({model:process.env.OUTM,prompt:process.env.OUTP,size:"832x1216",seed:+process.env.OUTS,response_format:"b64_json",loras:JSON.parse(process.env.OUTL)}))')
      w=0   # a model coming in from the external drive answers 503 for a minute or two: wait for it (up to 10 min)
      while :; do
        ans=$(curl -sS -m 900 -H "Authorization: Bearer $KEY" -H "content-type: application/json" -d "$body" -w '\n%{http_code}' "$LOCAL/v1/images/generations")
        code=$(printf '%s' "$ans" | tail -1); res=$(printf '%s' "$ans" | sed '$d')
        [ "$code" = 503 ] && [ $w -lt 600 ] || break
        echo "    (503: $(printf '%s' "$res" | head -c 120)… waiting 30 s)"; sleep 30; w=$((w + 30))
      done
      if [ "$code" != 200 ]; then echo "  ✗ $tag: HTTP $code $(printf '%s' "$res" | head -c 300)"; continue; fi
      printf '%s' "$res" | OUTF="$OUT/$tag.png" js 'require("fs").writeFileSync(process.env.OUTF,Buffer.from(j.data[0].b64_json,"base64"));console.log("  '"$tag"': label_burned "+(j.label_burned===true)+" · loras_applied "+JSON.stringify((j.loras_applied||[]).map(l=>[l.id,l.scale])))'
      echo "    $(( $(date +%s) - t0 )) s"
      "$PY" -c "import sys,io,base64;from PIL import Image;im=Image.open(sys.argv[1]);print('    png text AI-generated:',im.text.get('AI-generated'));im=im.convert('RGB');b=io.BytesIO();im.save(b,'JPEG',quality=88);print('===IMG $tag');print(base64.b64encode(b.getvalue()).decode());print('===END')" "$OUT/$tag.png"
    done
  done
  echo "✓ done (pictures only in this log; nothing kept on disk; sharing put back)"
  ;;
--edit-nude)
  # One picture the owner already approved (a generated, fictional adult in lingerie), sent base64 in EDIT_B64 (JPEG):
  # the same picture with the lingerie removed, on the edit route with Party Time, so the AI label is burned in. Seeds
  # from $2 (default 1401), tries $3 (default 2), Party Time scale $4 (default 0.8). JPEGs between ===IMG markers;
  # nothing is kept on disk. The caller age-checks every picture before anyone sees it.
  SEED="${2:-1401}"; N="${3:-2}"; PS="${4:-0.8}"
  # A job's env holds at most 20 variables of 2000 characters, so the picture comes in parts: EDIT_B64, EDIT_B64_2 …
  # EDIT_B64_20, then any args after the fourth, joined in that order.
  ALL="${EDIT_B64:-}"; for i in $(seq 2 20); do v="EDIT_B64_$i"; ALL="$ALL${!v:-}"; done
  shift $(( $# < 4 ? $# : 4 )); for a in "$@"; do ALL="$ALL$a"; done
  EDIT_B64="$ALL"
  [ -n "$EDIT_B64" ] || { echo "✗ EDIT_B64 (the picture, base64 JPEG) is required"; exit 2; }
  PY="$MUX_HOME/images-venv/bin/python"
  OUT="$MUX_HOME/logs/klein-adult-edit"; mkdir -p "$OUT"; chmod 700 "$OUT"
  printf '%s' "$EDIT_B64" | base64 -d > "$OUT/in.jpg" || { echo "✗ EDIT_B64 is not base64"; exit 2; }
  W=$("$PY" -c "import sys;from PIL import Image;w,h=Image.open(sys.argv[1]).size;W=832 if h>=w else 1216;H=round(W*h/w/16)*16;print(f'{W}x{H}')" "$OUT/in.jpg")
  echo "→ a temporary tenant (klein-adult-edit) with a key of its own; Party Time shared to it for this run only ($W)"
  api PUT /tenants/klein-adult-edit '{"name":"Adult edit for the owner (deploy/klein-adult.sh --edit-nude)","allowed":["image","image-edit","+adult-loras"]}' >/dev/null
  KEY=$(api POST /tenants/klein-adult-edit/keys '{"name":"deploy/klein-adult.sh --edit-nude"}' | js 'console.log(j.key)')
  cleanup() { api PATCH "/loras/klein-party-time" '{"tenants":["owner"]}' >/dev/null 2>&1 || true; api DELETE /tenants/klein-adult-edit >/dev/null 2>&1 || true; rm -rf "$OUT"; }
  trap cleanup EXIT
  api PATCH "/loras/klein-party-time" '{"tenants":["owner","klein-adult-edit"]}' >/dev/null || { echo "✗ no klein-party-time: run --install"; exit 1; }
  P="Keep this exact photograph: the same fictional adult woman aged 24, the same face, hair, body, pose, place, light and camera. Change only her clothes: she wears nothing, she is nude, her bra and briefs are gone. Natural breasts exactly as her body shape suggests, Her pubic area, low between her legs below the belly, is shaved smooth except for one very short, very thin trimmed landing strip there, no hair at the sides. Her chest, ribs and belly are smooth skin with no hair and no marks. Anatomically correct, natural skin texture, slim hands with five fingers. No jewellery."
  k=0
  while [ $k -lt "$N" ]; do
    k=$((k + 1)); t0=$(date +%s); tag="edit-$k"
    ans=$(curl -sS -m 900 -H "Authorization: Bearer $KEY" -F model=image-edit -F "prompt=$P" -F "size=$W" -F "seed=$((SEED + k))" -F image_source=generated -F response_format=b64_json -F "loras=[{\"id\":\"klein-party-time\",\"scale\":$PS}]" -F "image=@$OUT/in.jpg" -w '\n%{http_code}' "$LOCAL/v1/images/edits")
    code=$(printf '%s' "$ans" | tail -1); res=$(printf '%s' "$ans" | sed '$d')
    if [ "$code" != 200 ]; then echo "  ✗ $tag: HTTP $code $(printf '%s' "$res" | head -c 300)"; continue; fi
    printf '%s' "$res" | OUTF="$OUT/$tag.png" js 'require("fs").writeFileSync(process.env.OUTF,Buffer.from(j.data[0].b64_json,"base64"));console.log("  '"$tag"': label_burned "+(j.label_burned===true)+" · loras_applied "+JSON.stringify((j.loras_applied||[]).map(l=>[l.id,l.scale])))'
    echo "    $(( $(date +%s) - t0 )) s"
    "$PY" -c "import sys,io,base64;from PIL import Image;im=Image.open(sys.argv[1]);print('    png text AI-generated:',im.text.get('AI-generated'));im=im.convert('RGB');b=io.BytesIO();im.save(b,'JPEG',quality=88);print('===IMG $tag');print(base64.b64encode(b.getvalue()).decode());print('===END')" "$OUT/$tag.png"
  done
  echo "✓ done (pictures only in this log; nothing kept on disk; sharing put back)"
  ;;
*) echo "unknown mode $MODE (--install, --test, --check, --elin, --edit-nude)"; exit 2 ;;
esac
