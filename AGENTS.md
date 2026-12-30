# AGENTS.md — deployment & conventions for the WielandTech website

This repository builds the website image; the deployment manifests live in
`wielandtech-labs/w_homelab` under `clusters/{dev,qa,prod}/apps/website/`.
App development setup is in the README — this file covers how changes ship.

## Image tags drive deployments

`.github/workflows/docker-build.yml` publishes to
`ghcr.io/wielandtech-labs/w_tech`:

| Event | Tag | Deploys to |
|---|---|---|
| Push to `main` | `YYYYMMDD-HHMMSS-<shortsha>` | **Production** — https://raphaelwieland.com (via Flux image automation + `flux/image-updates/prod` fast-forward) |
| Push to any other branch | `dev-YYYYMMDD-HHMMSS-<shortsha>` | **Dev** — https://dev.wielandtech.com (auto-tracks newest dev tag) |
| Same-repo pull request | `pr-<number>-<shortsha>` | **Review app** — https://pr-<number>.review.wielandtech.com |

Never change these tag formats — Flux ImagePolicies and the review-app
automation parse them.

**Merging to `main` IS a production deploy.** Merge only after the change was
verified on its review app or in dev/QA, and run `/code-review` first.

## Promotion ladder

1. Open a PR → a `chore(review): deploy website pr-N` PR appears in w_homelab;
   merge it to deploy the review app. Closing the PR triggers cleanup.
2. Merge/push a branch → dev auto-deploys the newest `dev-*` tag.
3. Promote to QA (https://qa.wielandtech.com) — never hand-edit
   `clusters/qa/**` tags:
   ```bash
   gh workflow run promote.yaml -R wielandtech-labs/w_homelab -f app=website -f to_env=qa
   ```
4. Merge to `main` → prod. Post-merge deploy verification in w_homelab gates
   the rollout.

Rollback = revert the environment's HelmRelease image tag in w_homelab via PR
(or re-promote a known-good tag for QA).

A main run fails before it publishes anything if main has since changed files
this image is built from: the prod stamp is the run time, so re-running an old
run would deploy old code as the newest tag. Roll back by pinning, never by
re-running a run (w_homelab#2198).

## Build & infra notes

- Builds run on the shared org runner pool (`runs-on: homelab-dind`) with
  buildx `driver: remote` against the in-cluster buildkitd — there is no
  local Docker daemon, so `docker run` and service containers do NOT work.
- Images are signed before they are tagged: the build pushes by digest,
  then cosign signs it (keyless, GitHub OIDC), attaches a syft SPDX SBOM and
  SLSA provenance, and only then adds the deploy tags. A signing failure
  therefore means a red `build` and no deploy, never an unsigned deploy.
  Verify with `cosign verify ghcr.io/wielandtech-labs/w_tech:<tag>
  --certificate-identity-regexp
  '^https://github.com/wielandtech-labs/w_tech/\.github/workflows/docker-build\.yml@refs/heads/main$'
  --certificate-oidc-issuer https://token.actions.githubusercontent.com`
  (prod; dev and PR images carry their own ref in the identity). Actions in
  that workflow are pinned to commit SHAs because the job holds
  `id-token: write`; bump the SHA and the version comment together.
- The review-app dispatch still sends the legacy `w-tech-review-app` event;
  the homelab workflow supports it (defaults to `app=website`). The generic
  successor is `event_type: review-app` with `app` in the payload — migrate
  when convenient.
- Secrets (Django key, DB, OAuth, email) are SealedSecrets in w_homelab —
  never commit secrets or `.env` files here.
- **Adding a public hostname is an app change, not just a manifest change.**
  `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` are hardcoded lists in
  `wielandtech/settings.py` (no env var feeds them, despite what older docs
  suggested), and `CSP_HOSTS` in `wielandtech/middleware.py` gates the
  Content-Security-Policy header — miss it and the new host serves with no
  CSP. Merge the app change to `main` *before* the w_homelab ingress PR, or
  the new host returns `400 DisallowedHost` until the deploy lands.
- **One production host.** raphaelwieland.com is the personal site (blog,
  photography, accounts). wielandtech.com is a separate app now
  (`wielandtech-labs/w_portfolio`, static Astro): its nginx 308s every path it
  doesn't serve to raphaelwieland.com, and proxies `/api/metrics/` here
  in-cluster with `Host: raphaelwieland.com`, so keep that endpoint's path and
  shape stable: its `LiveStats.astro` reads fields from the JSON, and
  `ClusterMetricsViewTests.test_w_portfolio_contract` pins them. Remove a
  field only after w_portfolio has stopped reading it in prod. Top-level
  `errors` is the list of failed queries, so the 5xx card is `error_rate`.
  `latency.p99_ms` is `histogram_quantile`'s interpolated p99 over w_homelab's
  Traefik buckets (0.025–5 s), null at or past the top one
  (`TRAEFIK_TOP_BUCKET`). It, `traffic` and `error_rate` leave out `INGRESS_EXCLUDE`
  (monitoring, ntfy, Homepage: internal tools and long-lived streams).
  `merged_prs.count` (w_homelab, private) needs `HOMELAB_GITHUB_TOKEN`; without
  it the card is null, and after a GitHub failure it keeps the last count.
  `projects.<slug>` holds each w_portfolio case study's own SLOs; a new case
  study needs an entry in `PROJECTS` (`core/views.py`), live in prod before
  w_portfolio shows it, and a public blackbox target in w_homelab. The `Site` record (sitemap, password-reset links) points at
  raphaelwieland.com.
- Environment docs: `docs/onboarding-new-app.md` and `AGENTS.md` in
  `wielandtech-labs/w_homelab`.
