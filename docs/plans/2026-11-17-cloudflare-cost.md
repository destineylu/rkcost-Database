# Cloudflare Cost Access Preparation Implementation Plan

**Goal:** Prepare cost.ban-butterfly.top without creating DNS or public routes before separate approval.

**Architecture:** Dedicated rongke-cloudflared Compose project on host network, token-file mount (0600), localhost-only metrics. Existing Caddy loopback 8912 accepts the exact public Host and forwards HTTPS semantics. Django enforces verified Access RS256 JWT, exact issuer/audience and explicit email allowlist on the public host, then retains existing Django authentication/permissions. Existing LAN/Tailnet routes remain independent. Default public gate denies all until approved activation.

**Tech Stack:** Existing Django/Waitress/Caddy, official cloudflared, PyJWT + cryptography for origin validation.

## Confirmed read-only findings
- Existing three containers healthy; cloudflared absent on NAS. Code baseline 6079b5f, new isolated branch codex/cloudflare-cost-preparation.
- Tunnel costdata, UUID 188847e5-c1b3-4be1-a9e8-9894082e9a8a: inactive, zero replicas, no routes.
- Access cost exists and has one linked Allow policy cost-Authorized-Users (explicit one-email include, no Everyone/Bypass shown). Current application session is 24h; recommend only this application's session becomes 8h. Global defaults remain untouched.
- Team nexus-vscode.cloudflareaccess.com and application AUD obtained from read-only dashboard.
- Compromised token must be rotated by user; no old token consumed. Empty private token file prepared, 0600. Never print token, full environment, token-bearing dashboard installation command, or Docker inspect environment.

## Implementation and checks
1. Finish authoritative DNS/Workers conflict inventory; do not mutate zone or routes.
2. Add public-host security module with fail-closed configuration, JWT verification and direct-header spoof tests. Keep LAN/Tailnet behavior and session auth intact.
3. Add cost Caddy route, same-origin CSRF trust, exact Host. Add dedicated Compose and safe operations/preflight commands. Official image imported offline if necessary.
4. Build tagged candidate only. SQLite Backup API snapshot of NAS database into new isolated acceptance directory; no schema/business changes. Clone runtime needed for write tests, mount originals read-only. Start candidate only on a free loopback port.
5. Use synthetic signing keys/tokens solely for isolated checks: valid/missing/forged/expired/wrong issuer/wrong audience/unauthorized email, Django second login, CSRF, secure cookies, files, exports and no permission widening. No synthetic key trusted by live service.
6. Preserve old image and private configs; run no-migration compatibility check, deploy web/proxy-only config update after isolation passes. Snapshot with no business mutation; keep BGE/Tailscale unchanged. Regression LAN/Tailnet with actual login. Cost remains closed even on loopback without a valid Access token and enabled flag.
7. Connector may start only after user confirms fresh rotation and protected local token provision, and no-public-route state is rechecked. Otherwise leave prepared, not running. Never activate preexisting routes inadvertently.
8. Produce concrete public-approval checklist: only cost hostname DNS CNAME to this tunnel, exact HTTP 127.0.0.1:8912 origin, protect-with-Access required with exact team/AUD, Host pass-through, explicit-email Allow, 8h session and token rotation evidence. DNS/Workers/email records untouched.
9. After explicit public approval, recheck conflicts and Access, activate route/gate, then external/authorized/unauthorized/mobile tests; phone testing requires user's connected phone and cellular state. No claim of external acceptance before this stage.

## Rollback
Stop only cost-cloudflared; restore only this app image/Caddy/public-access config. Do not roll back business DB, original files, global DNS, other tunnels or Access apps. Any published DNS/route removal is scoped solely to cost, with the approved rollout's rollback authorization.

## Validated preparation outcome
- Access cost saved with 8h session and HttpOnly cookie; exact-email Allow unchanged. Other applications/global settings untouched.
- No exact cost DNS record, no configured zone Workers routes, Cache Rules/response rules and Page Rules all zero; no DNS writes.
- 61 Windows regression tests, 98 NAS Linux candidate tests, and 42 isolated origin HTTP checks passed. Isolated image/config rollback checked and test services stopped.
- Candidate application deployed using unchanged business volumes; LAN/Tailnet authenticated seven-menu and download SHA regression passed. Main business counts preserved, integrity ok.
- User subsequently explicitly confirmed rotation/provision. Owned 0600 token file matches the costdata tunnel; connector started only after a fresh read-only no-route check. Dashboard Healthy/one connector/no routes; Docker ready=200. Verified process SIGKILL auto-recovered in 2.05 seconds with business container IDs unchanged.
- No public route or DNS created; live public gate stays disabled. External/cellular/real Access login acceptance still requires separate explicit public approval; credential confirmation is not that approval.
