# Dependency and security updates

How this repository keeps its dependencies, CI actions and the production VM patched with
minimal manual effort.

## What runs automatically

| Layer | Mechanism | Result |
| --- | --- | --- |
| Python packages (`uv.lock`, both workspace packages) | Dependabot `uv` version updates, weekly | One grouped PR for minor/patch bumps; separate PRs for majors. |
| GitHub Actions (`.github/workflows/`) | Dependabot `github-actions` version updates, weekly | Grouped minor/patch PR; majors separate. |
| pre-commit hooks (`.pre-commit-config.yaml`) | Dependabot `pre-commit` version updates, weekly | One PR per hook. |
| Known vulnerabilities (CVE/GHSA) | Dependabot alerts + **security updates** (repo setting) | PR opened as soon as an advisory affects a locked version. |
| Merging | [`dependabot-auto-merge.yml`](../.github/workflows/dependabot-auto-merge.yml) | Patch/minor PRs are squash-merged automatically once CI passes. Majors get a comment and wait for a human. |
| Source code | CodeQL default setup (repo setting) | Code-scanning alerts on PRs and `main`, with suggested fixes. |
| Secrets | Secret scanning + push protection (repo setting) | Pushes containing recognised credentials are blocked. |
| Production VM OS | `unattended-upgrades`, enforced by `deploy/bootstrap.sh` | Ubuntu security updates applied daily; no automatic reboot. |

Version updates use a 7-day `cooldown` (uv and Actions), so a freshly published release, which
might be compromised or yanked, is not picked up and auto-merged immediately. Security updates
skip the cooldown.

## How the auto-merge gate works

Auto-merge only waits for **required** status checks. The `ci-ok` job in
[`python-ci.yml`](../.github/workflows/python-ci.yml) depends on every CI job (lock-check, lint,
security, pre-commit, test) and fails unless they all succeed. `ci-ok` is the single required
check in the `Default` branch ruleset on `main`. Python CI has no path filters, because a
required check that never starts would block the PR forever.

One-time repository settings this relies on:

- **Allow auto-merge**: Settings → General → Pull Requests.
- **Require `ci-ok`**: Settings → Rules → Rulesets → `Default` → *Require status checks to
  pass* → add `ci-ok` with source *GitHub Actions*. Leave "require branches to be up to date"
  off, so Dependabot PRs don't need serial rebases.
- **Release Please PRs**: these are pushed with `GITHUB_TOKEN`, which does not trigger
  workflows, so they never report `ci-ok`. Either add a `RELEASE_PLEASE_TOKEN` fine-grained PAT
  secret (contents + pull requests write), or add *Repository admin* to the ruleset's bypass
  list (mode: pull requests only) and merge release PRs with the bypass.

Without the required check, `gh pr merge --auto` merges a Dependabot PR immediately, without
waiting for CI.

## What still needs a human

- **Major version updates.** Read the changelog, then merge (or close and `@dependabot ignore`).
- **Failed auto-merge PRs.** If `ci-ok` fails, the PR stays open. Fix it on the Dependabot branch
  or close it.
- **Deploying to production.** Merged dependency updates only reach the VM when someone runs
  the [update procedure](deployment.md#rolling-out-updates). Redeploy after security fixes land.
- **Kernel/libc patches on the VM.** `unattended-upgrades` installs them, but they take effect
  only after a reboot. Check `/var/run/reboot-required` during routine maintenance.
- **Release notes.** Auto-merges are made by `GITHUB_TOKEN`, which does not trigger other
  workflows, so Release Please updates its release PR on the next human merge to `main`.
  `chore(deps)` commits are not listed in the changelog anyway.
