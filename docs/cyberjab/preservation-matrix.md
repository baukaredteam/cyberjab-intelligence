# Upstream feature preservation matrix

Initial source inventory at the pinned commit. QA ran a focused test batch. The end-to-end acceptance checks below remain pending. Record per-workspace results for navigation, secondary controls, settings, empty and error states, and server authorization. Runtime route registration, CLI, background and provider-only behavior require separate checks.

| Upstream surface | Evidence | Runtime acceptance |
| --- | --- | --- |
| Home, IOC Search and provider selection, related-data pivots, lookup history and AI reports | front-end navigation, IOC Search docs | Home and navigation work, select providers, replay a synthetic lookup, reopen/delete history item and report |
| Infrastructure search, Infra Pivot, history, jobs, graph and export | Infrastructure Hunting docs and routes | Fixture search, graph, cancel/resume, history and export |
| OpenDir, C2 catalog, exposure monitor, data feeds | Workbench navigation and backend services | Synthetic read/import and persisted settings, independent job state, no external probing |
| Today's Intelligence, threat actors and knowledge catalogs, Malware & Tools | Threat Intelligence and Knowledge docs | Filter fixtures, open details and compare result rendering |
| Ransomware overview, victims, groups, trends, regions, notes and crypto | Workbench navigation and ransomware snapshot tests | Render all subviews, snapshot persistence and error state |
| CTI articles, country and industry reports, vulnerability intelligence and malicious package index | Workbench navigation and API | Browse/index synthetic content and open report |
| YARA explorer, scanner and workbench | YARA docs and bulk action tests | Browse, validate and match a harmless fixture, preserve rule management |
| Similarity dashboard, entity management and comparison, Binary Lab, Binary Reversing and Malware Repository | Similarity and binary lab docs, history tests | Static fixture analysis and history; mark optional tool behavior individually |
| VirusTotal monitoring and sample downloader | Bulk downloader docs, monitoring frontend | Stubbed provider, confirm queue status and download metadata with harmless files |
| X Monitor, Breach Watcher, Credential Stealer and Discord C2 Dump | Workbench and backend modules | Synthetic inputs only, check rendering and storage authorization |
| Telegram Toolkit | Toolkit docs, limits and mode tests | Stubbed auth/provider, verify channel views, limits and errors |
| TI Case Manager and Hunting Library | Routers and TI case tests | Create, update, retrieve and export synthetic case; browse library |
| Sigma rules, stats, emerging, ATT&CK, manager and conversion | Sigma docs and navigation | Test benign rule conversion, list and management paths |
| Diagram, flowchart, mind map, map chart, Markdown, Mermaid and chart tools | Drawing docs and navigation | Create and export benign fixture through each editor |
| MANTIS AI, AI case/report and providers, agent/CLI/bridge surfaces | AI docs and backend modules | Stub models; inspect context and allowed operations; test authorization and reports |
| Workstation and team-server, login, administration, vault, settings and startup | Getting Started docs and auth tests | Smoke both startup modes, exercise authentication and masked keys, restore disposable data |
| Documentation website and bundled notices | Website package and LICENSE | Reproduce documentation build locally and verify attribution |
