# Certificate renewal: real Home Assistant validation

Test date: 2027-01-01. Results reported from a real Home Assistant installation,
using separate test containers and Pebble 2.10.1 as the isolated ACME CA.
No public domain, production CA, or production certificate was required.
Private host addresses, credentials and keys are intentionally omitted.

## Tested versions and scope

| Component | Version / configuration |
| --- | --- |
| Nginx Proxy Manager | 2.17.1 |
| NPMplus | Release 2026-12-19-r1, API build `2026-12-19-r1-2587d0b-2.15.1` |
| Nginx Proxy Insight | 0.1.0-dev.27 (NPM), 0.1.0-dev.29 (NPMplus) |
| ACME test CA | Pebble 2.10.1, shared isolated Docker test network |
| NPM API | Explicitly allowed HTTP for the isolated test instance |
| NPMplus API | HTTPS with the independently obtained SHA-256 pin |
| NPMplus time zone | Explicitly configured `Europe/Berlin` |

Both test instances were added as distinct Home Assistant config entries.
NPMplus product detection and inventory of the test certificate and a 404
host were confirmed. In both tests the certificate was issued with native
certificate management before requesting renewal from the integration.

## Observations

| Check | NPM 2.17.1 | NPMplus exact build |
| --- | --- | --- |
| Certificate detected in Home Assistant | Pass | Pass |
| Explicit instance-level renewal opt-in | Pass | Pass |
| Renewal requested from the dashboard | Pass | Pass |
| NPMplus additional revocation warning displayed | Not applicable | Pass |
| Backend acknowledgement and refreshed expiry displayed | Pass | Pass |
| Success status shown in the card | Pass | Pass |
| Independent OpenSSL expiry of the renewed certificate | Not recorded for this test | Pass |
| Home Assistant log filter after renewal | No matching lines | No matching lines |

- NPM: the displayed expiry moved from 2027-01-07 16:25 to
  2027-01-07 16:58 local time after the integration request.
  Native certificate management in the test environment had also issued
  certificates with 90-day and six-day lifetimes.
- NPMplus: the initial certificate expiry was independently read as
  `Jan 7 16:08:30 2027 GMT`. The dashboard correctly displayed
  2027-01-07 17:08 local time after the explicit time zone correction.
  After renewal, OpenSSL read `Apr 1 16:50:52 2027 GMT` and the dashboard
  displayed 2027-04-01 18:50 local time. This verifies the CET-to-CEST
  conversion as well as an actual newly extended certificate expiry.

The repeated Home Assistant log check was:

```bash
ha core logs | grep -Ei 'nginx_proxy_insight|nginx-proxy-insight'
```

It returned no matching lines after either action. This is limited evidence
for the integration; it is not a statement that all system logs were empty.

## Issues found and resolved during the test

- NPMplus reports the complete API build string, not just its image tag.
  Renewal is now enabled for the exact verified build, while unknown builds
  remain blocked.
- NPMplus writes certificate expiry in local container time without a zone.
  The integration now requires an explicit IANA zone for NPMplus renewal and
  resolves the expiry consistently in inventory and renewal readback. Without
  a zone, naive expiry remains unknown. Ambiguous/nonexistent daylight-saving
  transition times are not guessed. NPM's UTC handling is unchanged.
- The certificate time zone uses Home Assistant's searchable dropdown from
  the installed IANA database, available in all seven supported languages.
- In the NPMplus test, the initial HTTP challenge failed because the default
  page redirected to HTTPS. A dedicated 404 host for the test domain with
  TLS disabled allowed Pebble to fetch the challenge over HTTP. This was
  corrected in the test environment, without bypassing ACME validation.

## Automated validation

The development pre-releases were built by the repository's passing
validation workflows, including Python, native Home Assistant, security,
frontend/translation, hassfest and HACS checks:

- [0.1.0-dev.27](https://github.com/arator68/nginx-proxy-insight/releases/tag/0.1.0-dev.27):
  [workflow #161](https://github.com/arator68/nginx-proxy-insight/actions/runs/53161128733).
- [0.1.0-dev.29](https://github.com/arator68/nginx-proxy-insight/releases/tag/0.1.0-dev.29):
  [workflow #171](https://github.com/arator68/nginx-proxy-insight/actions/runs/53167871891).

## Remaining limitations / validation

- Active HTTPS host: verify the certificate actually presented by nginx
  before and after renewal; these tests used certificates not assigned to
  an active HTTPS host.
- Public CA and DNS challenge: no production Let's Encrypt/other CA or DNS-01
  renewal was tested.
- NPMplus can revoke the previous certificate before forcing reissuance.
  The warning and successful renewal were observed; independent revocation
  confirmation and a real failed-renewal recovery test were not performed.
  Keep experimental status and explicit acknowledgement.
- Broader NPMplus real-installation coverage (proxy/stream/redirection probes,
  restricted-account permissions, automatic reauthentication and activation
  writes/registry cleanup) is not established by this certificate test.
  The latter two features remain unsupported for NPMplus.

These results confirm the tested manual renewal path, not production
readiness for every upstream version or guaranteed uninterrupted HTTPS
service. No stable release or branch merge is implied by this report.
