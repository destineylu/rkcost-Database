# Windows → NAS Functional Parity Implementation Plan

**Goal:** Preserve seven business modules and restore secure document navigation without modifying live data or security policy.

**Architecture:** Existing Django views/services remain authoritative. Document discovery builds an in-memory directory tree only from search-authorized SourceOccurrences, uses opaque directory identifiers, and rechecks authorization on every request. Existing extraction receipt statuses and scoped contract associations supply metadata; original preview/download checks remain unchanged.

**Tech Stack:** Django, SQLite backup API, Docker isolated candidate, Playwright Chrome, SSH, DevSpace.

## Scope and decisions
User explicitly authorizes investigation, isolated coding/build/testing, and requests no incremental approvals. Live replacement, formal DB/security/public-route changes remain approval-gated. Baseline Windows main is read-only; NAS base 49b28ec. No new OCR/migration/Office implementation. Retain NAS runtime and permissions.

Alternatives considered: bypassing middleware (rejected: exposes unscoped legacy data); restoring legacy filesystem browser (rejected: Windows-specific and unsafe); integrate folder/filter/navigation into permission library (chosen: reuses authorization and source identities).

## Tasks
1. Inventory settings, URLs, middleware dispatch, templates/JS and seven-module functions; record evidence and reproducible classifications. Compare DB snapshots without writes to sources.
2. Add failing `tests/workbench/test_document_library_parity.py`: folder priority/navigation, multiword/name/project/contract search, real technical status/type filtering, denied sibling/name/count/ID isolation, filter persistence, no desktop links, role distinctions and revoked access.
3. Add `backend/workbench/document_library.py`; integrate in `document_views.library` and existing library template; route NAS administrator search into same secure UI, preserve Windows routing. Reuse status constants and ledger projection; apply content search to same filtered scope.
4. Run isolated regression suite covering prices, quotations/export, framework workflow, supplier amounts/cockpit, document scopes/watermarks/hash and NAS guards. Record exact counts/failures; do not count HTTP 200 as behavioral pass.
5. Snapshot NAS SQLite using backup API into a fresh restricted staging directory, copy runtime without originals migration, mount originals read-only; build candidate atop deployed image without replacing it. Verify database integrity/migrations, true historical queries A座装修改造/卫生间/actual contract number, real browser clicks/forms/previews/download hashes; save screenshots. All writes target copied DB/runtime.
6. Recheck LAN/Tailnet/public ingress and isolate failures from application regressions. Drill recovery on candidate only.
7. Produce audit inventory and report with exact computed totals, code/test/page evidence, unresolved limits, release image/commit and deployment/rollback commands. Commit only audited changes. Ask for live approval only with concrete candidate ready.

## Validation boundaries
Synthetic in-memory tests are regression fixtures, never evidence that real historical business is approved. Real snapshot browser acceptance is separately labelled. Missing credentials, external AI, permissions, simulation exclusions, and data deltas are reasons/UNVERIFIED until proven. No alteration of Windows 8886/8899 configuration, main branch, originals, formal prices/amounts/approvals, live containers or security config.
