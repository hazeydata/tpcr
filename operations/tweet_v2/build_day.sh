#!/bin/bash
# usage: build_day.sh DATE OUTDIR --history WTI_PARQUET (--predicted JSON [--observed JSON] | --csv PATH) [--park-hours CSV] [--closures CSV] [--forecast-only] [--png-only]
# Builds the forecast post (F-DATE.png, F-DATE-390.png, F-DATE.mp4, F-DATE.alt.txt) and, if observed WTI is given,
# the scorecard reply (R-DATE.png, R-DATE-390.png, R-DATE.mp4, R-DATE.alt.txt).
# F-DATE.png and F-DATE.mp4 are 1600x900; R-DATE.png and R-DATE.mp4 are 1600x880 (cropped from the 1600x900 render).
# Fails loudly on missing numbers.
# Env: PY (python with pandas+pyarrow, default python3), PYIMG (python with Pillow for the end-frame check, default $PY), CHROME (default google-chrome), FFMPEG (default ffmpeg).
# Fails closed (exit 3, font_unresolved on stderr) if the bundled card fonts do not render in $CHROME (fonts.py probe).
# Posts nothing and makes no network calls; operations/scripts/wti_*_tweet.py call it.
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); PY=${PY:-python3}; CHROME=${CHROME:-google-chrome}; FFMPEG=${FFMPEG:-ffmpeg}
export CHROME FFMPEG
D=$1; OUT=$2; shift 2
PNGONLY=0; ARGS=()
while [ $# -gt 0 ]; do case $1 in
  --png-only) PNGONLY=1;;
  --forecast-only) ARGS+=("$1");;
  --csv|--history|--predicted|--observed|--park-hours|--closures) ARGS+=("$1" "$2"); shift;;
  *) echo "unknown arg $1" >&2; exit 2;; esac; shift; done
mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
"$PY" -c "import shutil,sys,tempfile; g=shutil.disk_usage(tempfile.gettempdir()).free/2**30; sys.exit(0 if g>=2 else 'low disk on tmp: %.1fG'%g)"
"$PY" "$H/cards.py" "$D" "$OUT" ${ARGS[@]+"${ARGS[@]}"}
# All four parks closed (TPCR-TWEET-V2-CLOSED-ROW-001 R1): no card, no post.
[ -f "$OUT/skipped_all_closed" ] && { echo "skipped_all_closed $D"; exit 0; }
PROF=$(mktemp -d "${TMPDIR:-/tmp}/tpcr-shot-XXXXXX"); trap 'rm -rf "$PROF"' EXIT
chrome_shot(){ timeout 90 "$CHROME" --headless=new --no-first-run --disable-extensions --no-default-browser-check --no-sandbox --disable-gpu --hide-scrollbars --window-size=1600,900 --virtual-time-budget=2000 --user-data-dir="$PROF" --screenshot="$2" "file://$1" >/dev/null 2>&1 || true
        [ -s "$2" ] || { echo "render failed: $2" >&2; exit 1; }; }
R_H=880  # observed reply card is cropped to 1600x880 after the label trim, TPCR-OBSERVED-LABEL-TRIM-2026-12-17
shot(){ chrome_shot "$1" "$2"
        if [ -n "${3:-}" ]; then "$FFMPEG" -y -loglevel error -i "$2" -vf "crop=1600:$3:0:0" "${2%.png}.crop.png" && mv "${2%.png}.crop.png" "$2"; fi
        "$FFMPEG" -y -loglevel error -i "$2" -vf scale=390:-1:flags=lanczos "${2%.png}-390.png"; }
# Font gate (TPCR-CARD-FONTS-001): Chrome silently falls back to serif when a font does not load. Render the font probe
# with the same Chrome and flags as the cards; unless both families resolve, exit 3 (font_unresolved) and build nothing.
"$PY" "$H/fonts.py" probe-html "$PROF/fontprobe.html"
chrome_shot "$PROF/fontprobe.html" "$PROF/fontprobe.png"
"${PYIMG:-$PY}" "$H/fonts.py" check-png "$PROF/fontprobe.png" || exit $?
for K in F R; do
  [ -f "$OUT/$K-$D.html" ] || continue
  CH=""; [ $K = R ] && CH=$R_H
  shot "$OUT/$K-$D.html" "$OUT/$K-$D.png" "$CH"
  if [ $PNGONLY = 0 ]; then
    if [ $K = F ]; then JS=$H/anim_forecast.js; V=F; else JS=$H/anim_reply.js; V=A; fi
    "$H/render_anim.sh" "$OUT/$K-$D.html" "$JS" $V 7.0 "$OUT/$K-$D.mp4" "$OUT/.$K-$D-lastframe.png" "$CH"
    "${PYIMG:-$PY}" - "$OUT/$K-$D.png" "$OUT/.$K-$D-lastframe.png" <<'PYEOF'
import sys; from PIL import Image, ImageChops
a,b=[Image.open(p).convert("RGB") for p in sys.argv[1:]]
assert ImageChops.difference(a,b).getbbox() is None, f"animation end != static card: {sys.argv[1]}"
print("anim end frame == static PNG:", sys.argv[1])
PYEOF
    rm "$OUT/.$K-$D-lastframe.png"
  fi
done
ls -1 "$OUT"
