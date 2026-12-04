#!/usr/bin/env bash
set -euo pipefail

: "${GH_TOKEN:?GH_TOKEN must be set in the repository Actions secrets}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"
: "${GITHUB_EVENT_PATH:?GITHUB_EVENT_PATH is required}"

api="https://api.github.com/repos/$GITHUB_REPOSITORY"
auth=(-H "Authorization: Bearer $GH_TOKEN" -H "Accept: application/vnd.github+json" -H "X-GitHub-Api-Version: 2022-11-28")

pr_number="$(jq -r '.pull_request.number // empty' "$GITHUB_EVENT_PATH")"
[ -n "$pr_number" ] || { echo "No pull request in this event; nothing to merge."; exit 0; }

pr="$(curl -fsS "${auth[@]}" "$api/pulls/$pr_number")"
login="$(jq -r '.user.login' <<<"$pr")"
[ "$login" != "dependabot[bot]" ] || { echo "Dependabot PR; leaving to dependabot-automerge."; exit 0; }
base_ref="$(jq -r '.base.ref' <<<"$pr")"
head_sha="$(jq -r '.head.sha' <<<"$pr")"
mergeable="$(jq -r '.mergeable' <<<"$pr")"

files=()
page=1
while [ "$page" -le 10 ]; do
  resp="$(curl -fsS "${auth[@]}" "$api/pulls/$pr_number/files?per_page=100&page=$page")"
  count="$(jq 'length' <<<"$resp")"
  mapfile -t page_files < <(jq -r '.[].filename' <<<"$resp")
  files+=("${page_files[@]}")
  [ "$count" -lt 100 ] && break
  page=$((page + 1))
done

blocked=()
rules_b64="$(curl -fsS "${auth[@]}" "$api/contents/.github/no-auto-merge-paths?ref=$base_ref" | jq -r '.content // empty' || true)"
if [ -n "$rules_b64" ]; then
  scratch="$(mktemp -d)"
  trap 'rm -rf "$scratch"' EXIT
  git init -q "$scratch"
  printf '%s' "$rules_b64" | base64 -d > "$scratch/.gitignore"
  status=0
  matched="$(printf '%s\n' "${files[@]}" | git -C "$scratch" check-ignore --no-index --stdin)" || status=$?
  case "$status" in
    0) mapfile -t blocked < <(printf '%s\n' "$matched") ;;
    1) ;;
    *) echo "could not apply .github/no-auto-merge-paths" >&2; exit 2 ;;
  esac
fi
for f in "${files[@]}"; do [ "$f" = ".github/no-auto-merge-paths" ] && blocked+=("$f"); done
mapfile -t blocked < <(printf '%s\n' "${blocked[@]:-}" | sed '/^$/d' | sort -u)

if [ "${#blocked[@]}" -gt 0 ]; then
  paths="$(printf '%s\n' "${blocked[@]}")"
  body="Auto-merge was skipped: this pull request changes a path that .github/no-auto-merge-paths protects. Merge it yourself once reviewed.\n\n\`\`\`\n$paths\n\`\`\`"
  curl -fsS "${auth[@]}" -X POST "$api/issues/$pr_number/comments" \
    -d "$(jq -n --arg body "$body" '{body: $body}')" >/dev/null
  echo "Auto-merge held back for PR #$pr_number"
  exit 1
fi

[ "$mergeable" = "true" ] || { echo "PR #$pr_number is not mergeable (mergeable=$mergeable)" >&2; exit 1; }
curl -fsS "${auth[@]}" -X PUT "$api/pulls/$pr_number/merge" \
  -d "$(jq -n --arg sha "$head_sha" '{merge_method: "merge", sha: $sha}')" >/dev/null
echo "Merged PR #$pr_number"
