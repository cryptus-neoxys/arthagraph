# Security policy

## Reporting a vulnerability

Use GitHub private vulnerability reporting: open the repository's **Security** tab and choose
**Report a vulnerability**. Do not open a public issue for a suspected vulnerability.

Include the affected URL or commit, a reproduction, and the impact you expect. We acknowledge
reports within three business days and aim to ship a fix within 30 days. There is no paid bounty
program. We will credit reporters who want credit.

## Runtime posture

ArthaGraph is a static, read-only product. The public site is precompiled HTML, JSON, and Parquet
served by Cloudflare Workers Static Assets and R2. There is no application database, no login, no
cookie, no session, and no request-time query service.

The data contains official aggregate statistics only. It carries no citizen PII, no IEPF records,
and no consumer-level financial data. Do not send personal data in an issue, pull request, or
security report.

## Licensed data boundaries

- TradeStat facts use the `GODL-India` license.
- NSDL FPI and AMFI facts use `Upstream-Attributed-NonCommercial-Research`.
- The project does not redistribute NSE or BSE prices, OHLCV, bhavcopy, or Nifty index values.
- New sources need a license tag, a source URL, and source attribution before they can be merged.
- Do not scrape a portal or add data whose license forbids redistribution.

## Supply chain and secrets

Third-party GitHub Actions are pinned to full commit SHAs. Dependabot updates Actions, pnpm, and
uv dependencies weekly. CI runs gitleaks, and every workflow declares explicit permissions rather
than `write-all`.

Secrets live in GitHub Repository Secrets and Cloudflare. The repository contains only placeholder
keys in `.env.example`. If you find a committed credential, report it privately and rotate it
immediately; assume it is compromised.

## Out of scope

- Upstream portal outages and rate limiting.
- Volumetric denial of service that does not bypass a control.
- Social engineering of maintainers.
- Automated scanner output without a reproducible impact.

## Disclosure

We follow coordinated disclosure. We will agree on a publication date with the reporter, normally
within 90 days of the fix or sooner if the issue is already public.
