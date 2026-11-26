# MANTIS upstream baseline

Status: independent static checks, focused upstream tests, isolated startup, authentication, targeted browser smoke and website build are complete. Full behavioral preservation remains open.

- Upstream: https://github.com/fareedfauzi/MANTIS
- Pinned commit: 305520adbf3b0a7b121f7161cb8b13acfe9bb176
- License at pin: MIT, copyright 2026 fareedfauzi.
- Local baseline: full clone, 160 commits reachable from pinned main, 26 additional remote branches, no tags observed at clone. GitHub Actions in the private destination were disabled and read back before import. Upstream includes a GitHub Pages deployment workflow.
- Architecture evidence: [FastAPI application](../../backend/main.py), [authentication and vault](../../backend/auth_service.py), [workbench](../../frontend/index.html), [storage](../data-and-storage.md), [AI](../mantis-ai.md), [API reference](../api-reference.md), [website](../../website/package.json). The website is a separate Astro project.
- Local toolchain observed: Git 2.38.1, Python 3.14.4 and Node 24.15.0. Application requirements were absent in that interpreter at initial inspection. Record the runtime supported by upstream and isolate the target dependency environment before execution.

## M0 evidence and decision

- Chief CTI verified the destination main SHA, reviewed the baseline source, parsed 294 backend Python files and syntax-checked 37 frontend JavaScript files. The Python parser reported the upstream invalid escape warning in `backend/sigma_updater.py`.
- QA Release independently reported 141 passing tests in 12 files with synthetic fixtures and Python 3.14.4, including 57 audit regression checks. Nine initial errors were attributed to missing Beautiful Soup, then cleared after dependency setup. This batch excludes the live-server authentication test.
- QA recorded workstation and team-server launches on an internal Docker network with outbound traffic blocked. The authentication workflow passed 12 checks (exit 0). Browser smoke covered Home, IOC Search with offline provider errors, Today's Intelligence, YARA Workbench and team-server login. The complete team-server log and a workstation excerpt were retained.
- The independent website run completed `npm install` and `npm run build` with exit 0. Astro checked 15 files and reported zero errors, warnings or hints.
- YARA Rule Explorer, Sample Scanner, other unlisted UI workflows and live provider behavior remain outside this run. Backend research identified 425 direct HTTP decorators, a source count rather than a runtime route count.
- Independent Git verification found matching names and SHAs for all 27 upstream branches. The private repository has one additional documentation branch. Both symbolic HEADs point to main.
- CTI-16 tracks reproducible upstream verification. CTI-13 tracks the design security findings, with workforce access, customer-private discovery and model egress requiring independent closure. M1 remains blocked until these M0 criteria are met and Chief CTI records GO. Record exceptions with explicit scope and supporting evidence.

[Preservation verification](https://linear.app/cti-qc/issue/CTI-16/accept-the-pinned-mantis-preservation-baseline) · [Security design](https://linear.app/cti-qc/issue/CTI-13/approve-workforce-and-customer-access-design)

## Verification contract

1. Record branch and base SHA, Git object integrity, versions and operating mode. Validate the source against the pinned upstream tree.
2. Review dependency and startup behavior before invoking scripts. Run with synthetic fixtures and disposable writable data, no credentials, external calls stubbed or blocked. Capture package versions, exact commands, exit codes and failures.
3. Run upstream tests in desktop and team-server contexts where applicable. Verify API and browser smoke coverage from the preservation matrix and record optional provider coverage separately. Verify the standalone documentation build and CLI surfaces.
4. For each case, record expected and observed behavior, upstream failure or blocker, and the matching repeated measurement on the change branch. M0 acceptance requires independently reproducible evidence and explicit treatment of any uncovered surface.
