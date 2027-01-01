# Changelog

## 0.1.0

First stable release targeting Nginx Proxy Manager 2.17.1, with experimental
support for NPMplus. Read-only monitoring is the default.

### Features

- Native Home Assistant configuration, multiple independent instances, API
  status/version and device/entity discovery for proxy hosts, redirections,
  TCP/UDP streams, 404 hosts and SSL certificates.
- Modular dashboard with central health and per-resource summaries, expandable
  details, optional local maintenance, and localized timestamps and status.
- Optional HTTP/HTTPS, redirect, 404 and TCP reachability checks; 24-hour,
  7-day and 30-day observed availability, outage, downtime and hourly
  response/connection-time statistics. UDP is not actively probed.
- SSL certificate inventory with expiry and configurable NPMplus certificate
  time zone; explicit, administrator-confirmed manual Certbot renewal.
- Native and dashboard translations in German, English, Dutch, Italian,
  French, Polish and Spanish.
- Optional NPM 2.17.1 activation controls and confirmed registry cleanup,
  off by default; read-only account support and explicit HTTP opt-in.
- Experimental NPMplus monitoring over verified HTTPS, including optional
  independently verified certificate fingerprint pinning. NPMplus activation
  writes and automatic device cleanup remain disabled.

### Validation and limitations

- Combined development build `0.1.0-dev.30` passed the Python, native Home
  Assistant, security, frontend, hassfest and HACS checks and was installed
  successfully in a real Home Assistant instance with three server entries.
- Manual renewal was tested on NPM 2.17.1 and NPMplus
  `2026-12-19-r1-2587d0b-2.15.1` using an isolated Pebble ACME CA.
- **NPMplus manual renewal remains experimental and off by default.** The
  tested stable NPMplus release can revoke the previous certificate and
  does not reload nginx after manual renewal. Do **not** use this action for
  active production certificates on that release. A fix exists in upstream
  develop ([issue #4244](https://github.com/ZoeyVid/NPMplus/issues/4244));
  future stable versions require separate verification.
- Renewal confirmation is not proof of certificate deployment. Active NPM
  HTTPS deployment after renewal, public CA/DNS-01 and real failed-renewal
  recovery remain untested. Broader NPMplus real-installation coverage and
  real-server validation of optional NPM activation writes remain limited.
- Other server versions and interactive two-factor authentication are not
  verified/supported by these test results.

See the [certificate renewal validation report](docs/certificate-renewal-validation.md)
and [API contract](docs/api-contract.md) for the full evidence and safety scope.
