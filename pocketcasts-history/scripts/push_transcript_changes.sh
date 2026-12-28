#!/usr/bin/env bash
# Commit and push transcript/stat changes to main.
# If main moved while the job ran, merge this run's transcripts into the new
# main and rebuild the stats there instead of dropping the work.
set -euo pipefail

message="$1"
scripts=pocketcasts-history/scripts
store=pocketcasts-history/transcripts

git config user.name "github-actions[bot]"
git config user.email "github-actions[bot]@users.noreply.github.com"

deploy_pages() {
  # Pushes made with GITHUB_TOKEN may not start a Pages build on their own.
  if [ -n "${GITHUB_REPOSITORY:-}" ]; then
    gh api -X POST "repos/${GITHUB_REPOSITORY}/pages/builds" >/dev/null || true
  fi
}

stage() {
  python3 "$scripts/transcript_store.py" save
  git add pocketcasts-history/ docs/
}

stage
if git diff --staged --quiet; then
  echo "No transcript changes"
  exit 0
fi
git commit -q -m "$message"
if git push origin HEAD:main; then
  deploy_pages
  exit 0
fi

echo "main moved; merging this run's transcripts into the latest main"
keep="$(mktemp -d)"
cp "$store/full.sqlite" "$keep/full.sqlite"
if [ -f "$store/show-harvest-skip.json" ]; then
  cp "$store/show-harvest-skip.json" "$keep/"
fi
git fetch origin main
git reset -q --hard origin/main
rm -f "$store/full.sqlite" "$store/full.sqlite.source" "$store/full.sqlite-wal" "$store/full.sqlite-shm"
python3 "$scripts/transcript_store.py" load
python3 - "$keep/full.sqlite" <<'EOF'
import json, sqlite3, sys
sys.path.insert(0, "pocketcasts-history/scripts")
import transcript_store as ts

episodes = json.loads((ts.TABLES / "episodes.json").read_text(encoding="utf-8"))
index = {}
for i, ep in enumerate(episodes):
    index.setdefault((ts._norm(ep.get("p")), ts._norm(ep.get("e"))), i)
dst = ts.connect()
ts.repair_episode_indices(dst, episodes)
have = {
    (ts._norm(p), ts._norm(e)): (i, src, int(c or 0))
    for i, p, e, src, c in dst.execute("SELECT episode_idx, podcast, episode, src, chars FROM transcripts")
}
src_conn = sqlite3.connect(sys.argv[1])
merged = 0
for p, e, src, url, chars, text in src_conn.execute(
    "SELECT podcast, episode, src, url, chars, text FROM transcripts"
):
    key = (ts._norm(p), ts._norm(e))
    if key not in index:
        continue
    cur = have.get(key)
    if cur and (cur[2] >= int(chars or 0) or cur[1] in ("transcript", "youtube", "stt") and cur[2] >= 2000):
        continue
    idx = cur[0] if cur else index[key]
    ep = episodes[idx]
    merged += int(ts.upsert_full(dst, idx, text, src=src, podcast=ep.get("p"), episode=ep.get("e"), url=url))
dst.commit()
dst.close()
print(f"merged {merged} transcripts from this run")
EOF
if [ -f "$keep/show-harvest-skip.json" ]; then
  cp "$keep/show-harvest-skip.json" "$store/"
fi
python3 "$scripts/refresh_themes_from_transcripts.py"
python3 "$scripts/audit_transcript_alignment.py"
stage
if git diff --staged --quiet; then
  echo "Nothing left to push"
  exit 0
fi
git commit -q -m "$message"
git push origin HEAD:main
deploy_pages
