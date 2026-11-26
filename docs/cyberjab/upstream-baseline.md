# MANTIS upstream baseline

Status: source inventory started. Runtime verification and independent acceptance are pending.

- Upstream: https://github.com/fareedfauzi/MANTIS
- Pinned commit: 305520adbf3b0a7b121f7161cb8b13acfe9bb176
- License at pin: MIT, copyright 2026 fareedfauzi.
- Local baseline: full clone, 160 commits reachable from pinned main, 26 additional remote branches, no tags observed at clone. GitHub Actions in the private destination were disabled and read back before import. Upstream includes a GitHub Pages deployment workflow.
- Architecture evidence: [FastAPI application](../../backend/main.py), [authentication and vault](../../backend/auth_service.py), [workbench](../../frontend/index.html), [storage](../data-and-storage.md), [AI](../mantis-ai.md), [API reference](../api-reference.md), [website](../../website/package.json). The website is a separate Astro project.
- Local toolchain observed: Git 2.38.1, Python 3.14.4 and Node 24.15.0. Application requirements were absent in that interpreter at initial inspection. Record the runtime supported by upstream and isolate the target dependency environment before execution.

## Verification contract

1. Record branch and base SHA, Git object integrity, versions and operating mode. Validate the source against the pinned upstream tree.
2. Review dependency and startup behavior before invoking scripts. Run with synthetic fixtures and disposable writable data, no credentials, external calls stubbed or blocked. Capture package versions, exact commands, exit codes and failures.
3. Run upstream tests in desktop and team-server contexts where applicable. Verify API and browser smoke coverage from the preservation matrix and record optional provider coverage separately. Verify the standalone documentation build and CLI surfaces.
4. For each case, record expected and observed behavior, upstream failure or blocker, and the matching repeated measurement on the change branch. M0 acceptance requires independently reproducible evidence and explicit treatment of any uncovered surface.
