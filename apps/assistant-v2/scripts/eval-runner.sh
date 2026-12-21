#!/usr/bin/env bash
# Start a GitHub Actions runner in a container, for one run of .github/workflows/evals.yml. The runner takes one job,
# then unregisters and the container is deleted. Stop with Ctrl+C.
#
# The repo is public, so a job from a stranger's pull request must not reach this computer. Keep the container closed:
# no volumes (never the Docker socket), no added capabilities, and no start unless GitHub asks for approval first.
set -euo pipefail
cd "$(dirname "$0")"

IMAGE=ghcr.io/actions/actions-runner:2.339.1 # GitHub sends no jobs to a runner over 63 days behind a new release

fail() { echo "eval-runner.sh: $*" >&2; exit 1; }

command -v gh >/dev/null || fail "gh is not installed (brew install gh)"
docker info >/dev/null 2>&1 || fail "Docker is not running"
curl -fsS -m 3 http://localhost:11434/api/tags >/dev/null || fail "Ollama is not reachable at http://localhost:11434 (start Ollama)"

repo=$(gh repo view --json nameWithOwner -q .nameWithOwner) || fail "gh cannot read the repo (gh auth login)"
approval="repos/$repo/actions/permissions/fork-pr-contributor-approval"
policy=$(gh api "$approval" -q .approval_policy) || fail "cannot read who needs approval to run workflows"
[ "$policy" = all_external_contributors ] || fail "outside pull requests can run without approval. Fix it first:
  gh api -X PUT $approval -f approval_policy=all_external_contributors"

RUNNER_TOKEN=$(gh api -X POST "repos/$repo/actions/runners/registration-token" -q .token) || fail "cannot get a registration token"
export RUNNER_TOKEN # passed by name, so the token is in no command line

# macOS sleeps when idle, even during a job.
awake=()
if command -v caffeinate >/dev/null; then awake=(caffeinate -i); fi

# The token is removed from the environment before the runner starts, so a job cannot read it.
# shellcheck disable=SC2016 # the container's shell expands these, not this one
exec ${awake[@]+"${awake[@]}"} docker run --rm -it --name evals-runner \
  --cap-drop ALL --security-opt no-new-privileges --memory 4g --pids-limit 512 \
  -e RUNNER_TOKEN -e REPO_URL="https://github.com/$repo" "$IMAGE" \
  bash -c './config.sh --unattended --ephemeral --replace --name evals-docker --no-default-labels --labels evals \
      --url "$REPO_URL" --token "$RUNNER_TOKEN" && unset RUNNER_TOKEN && exec ./run.sh'
