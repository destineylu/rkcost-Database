# NAS Business Deployment Implementation Plan

> Execute within this isolated worktree under the user's explicit autonomous-deployment authorization.

**Goal:** Run a verified copy of the real preview registry independently on UGREEN NAS, without touching the Windows formal database.

**Architecture:** Dedicated Compose project; non-root Waitress/Django with SQLite IMMEDIATE transactions and persistent volumes; originals read-only; separate internal BGE service. Bind only NAS LAN and Tailnet addresses. Preserve source identities and approvals; redirect file access through a verified manifest.

**Tech Stack:** Python 3.12, Django 5.2, Waitress, SQLite, Docker Compose, llama.cpp BGE GGUF.

## Investigation

HEAD f90e321; main has untracked user documents and is untouched. SSH key and Docker access work. NAS has 15GiB RAM, 12GiB available, 1.8TB free. Target directory absent. Only Tailscale container exists, host networking. Ports 80/443 belong to UGOS; never reuse. Docker Hub times out; try a per-image mirror without daemon changes. Preview quick_check passes; 5 contract versions, 135 suppliers, 5979 source occurrences, 6960 native price candidates, 2 published prices. Publication and candidate states remain distinct.

## Tasks

1. Create `backend/settings_nas_business.py`, dedicated headers and Linux path manifest support. Use standard CSRF checks, exact hosts, new keys, OCR disabled, isolated cookies. Block desktop opener routes in NAS. No inherited Windows settings side effects.
2. Create `Dockerfile.nas-business`, `compose.nas-business.yml`, `scripts/deployment/nas_business.py` and operations script. Use read-only root, dropped capabilities, bounded resources, persistent runtime/database/config/log/backup and originals volumes. Production WSGI only.
3. Create migration utility. Open only preview DB in SQLite read-only mode, Backup API snapshot, quick/integrity/foreign-key checks and table-count baseline. Hash all copied files; include existing runtime evidence and indexes, exclude credentials, desktop helper, old backups. Resolve references and compare stored SHA without rewriting identities.
4. Transfer to fresh `/volume1/docker/rongke-workbench`; verify manifest again on NAS. Disable copied legacy logins and sessions only on the isolated DB. Generate new admin and app/embedding secrets privately. Migrate only the copy if needed. No business approvals.
5. Build and start isolated stack on unused 8910 bound specifically to LAN/Tailnet. Add HTTPS after validating a dedicated private ingress that does not affect UGOS. No Funnel or public listeners.
6. Run seven-module HTTP tests, authenticated previews/download hashes for Excel/PDF/Word, export, permissions/CSRF/host denial, semantic inference and index query. Real-data read tests never approve records. Write tests use disposable acceptance copy.
7. Restart containers, verify persistent data and restart policies. Exercise consistent backup and restore into disposable directory; do not reboot whole NAS without authorization. Deliver actual results and remaining limitations.

## Acceptance and safety gates

Never open `runtime/registry/registry.sqlite3` on Windows. No OCR, deletion, firewall, sudoers, global Docker permissions, public ports, or old secret copying. External AI requires a newly provisioned key; do not silently reuse old credentials. Preserve read-only source snapshot and migration baseline. SQLite is suitable for light concurrent office use; document measured limits and PostgreSQL follow-up if needed. Report unsupported CAD preview clearly; authorized original download remains available.
