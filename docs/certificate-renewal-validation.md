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

## Active NPMplus HTTPS listener: upstream limitation confirmed

A Certbot certificate (ID 2) was assigned to the isolated NPMplus 404 host
`npmplus-test.example.test`. OpenSSL checked the certificate presented via SNI
on the local HTTPS listener, independently of the certificate inventory:

```bash
docker exec npmplus-test sh -c 'openssl s_client -connect 127.0.0.1:443 -servername npmplus-test.example.test </dev/null 2>/dev/null | openssl x509 -noout -serial -enddate -fingerprint -sha256'
```

| Observation | Serial | Expiry (UTC) |
| --- | --- | --- |
| Initially presented by HTTPS | `32B88B5297CE6230` | 2027-04-01 16:50:52 |
| Certificate file after HA renewal | `1E403EC08675EBE9` | 2027-01-07 17:00:54 |
| HTTPS after HA renewal, before reload | `32B88B5297CE6230` | 2027-04-01 16:50:52 |
| HTTPS after manual reload | `1E403EC08675EBE9` | 2027-01-07 17:00:54 |
| HTTPS after a second renewal via the native NPMplus UI (no reload) | `1E403EC08675EBE9` | 2027-01-07 17:00:54 |

The native UI showed the second renewal completed with new expiry
2027-04-01 19:05:59 Europe/Berlin; the HTTPS listener still presented the old
certificate. The first manual reload was tested exclusively in the isolated
container using `nginx -t && nginx -s reload` and caused the served serial and
SHA-256 fingerprint to match the newly issued certificate file. No production
host was changed. A shorter Pebble validity period is possible and does not
in itself indicate failed issuance.

This independently reproduces [upstream issue #4244](https://github.com/ZoeyVid/NPMplus/issues/4244).
In the tested release, [`renew()`](https://github.com/ZoeyVid/NPMplus/blob/2026-12-19-r1/backend/internal/certificate.js#L747-L779)
omits the reload present in scheduled renewal. The maintainer confirmed the
fix in upstream develop, where `renew()` now calls `internalNginx.reload()`.
The tested stable version still has the defect. Do not use manual renewal for
active production certificates on this NPMplus build. The integration reports
API confirmation, not deployment; it does not add an SSH/Docker reload or
modify the server independently. Retest a future fixed stable release before
expanding support or removing the experimental warning.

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
- [0.1.0-dev.30](https://github.com/arator68/nginx-proxy-insight/releases/tag/0.1.0-dev.30):
  [workflow #180](https://github.com/arator68/nginx-proxy-insight/actions/runs/53172054214).

## Final combined development installation

On 2027-01-01, the maintainer installed `0.1.0-dev.30` in Home Assistant. All
three configured instances (the existing NPM installation, the NPM test
instance and the NPMplus test instance) displayed API status OK and their
expected inventory. The existing NPM dashboard showed five reachable proxy
hosts, a correct redirect, a correct 404 response and the intentionally
unreachable TCP test stream. The expected certificates and expiry dates were
visible in the test instances. The Home Assistant integration log filter
returned no matching lines. After refreshing the browser cache, the updated
NPMplus warning describing the missing reload and revocation risks appeared.
No further manual renewal or activation-write test was performed during this
final installation check.

## Remaining limitations / validation

- Active HTTPS host: NPMplus was tested with an assigned certificate, exposing
  the upstream missing reload defect described above. Active HTTPS deployment
  after manual renewal on standard NPM 2.17.1 remains untested.
- Public CA and DNS challenge: no production Let's Encrypt/other CA or DNS-01
  renewal was tested.
- NPMplus can revoke the previous certificate before forcing reissuance.
  The warning and successful renewal were observed; independent revocation
  confirmation and a real failed-renewal recovery test were not performed.
  Keep experimental status and explicit acknowledgement of both revocation
  and missing reload risks.
- Broader NPMplus real-installation coverage (proxy/stream/redirection probes,
  restricted-account permissions, automatic reauthentication and activation
  writes/registry cleanup) is not established by this certificate test.
  The latter two features remain unsupported for NPMplus.

These results confirm the tested manual renewal path, not production
readiness for every upstream version or guaranteed uninterrupted HTTPS
service. A successful deployment of the renewed certificate was observed only
following an explicit reload in the isolated NPMplus test container.
