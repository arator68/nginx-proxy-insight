# API contract (NPM v2.17.1)

The first foundation follows the upstream [API schema](https://github.com/NginxProxyManager/nginx-proxy-manager/tree/v2.17.1/backend/schema), not the appearance of the NPM web UI.

| Endpoint | Purpose |
| --- | --- |
| GET /api/ | Public API status, setup flag and version |
| POST /api/tokens | Authenticate with identity and secret |
| GET /api/tokens | Refresh an existing bearer token |
| GET /api/nginx/proxy-hosts | Visible configured proxy hosts (`proxy_hosts.view`) |
| GET /api/nginx/redirection-hosts | Visible configured redirection hosts (`redirection_hosts.view`); independent read-only inventory |
| GET /api/nginx/certificates | Visible certificate metadata (`certificates.view`) |
| GET /api/users/me?expand=permissions | Positive evidence of the current account's visibility and resource view rights (only when cleanup is enabled) |

| GET /api/nginx/proxy-hosts/{id} | Fresh activation flag and creation/modification evidence for an explicitly coupled switch |
| POST /api/nginx/proxy-hosts/{id}/disable | Native disable (only explicit opt-in maintenance switch) |
| POST /api/nginx/proxy-hosts/{id}/enable | Native enable (only confirmed restoration via the maintenance switch) |
| GET /api/nginx/redirection-hosts/{id} | Read exact redirection activation, creation, configuration and revision evidence before and after a control |
| POST /api/nginx/redirection-hosts/{id}/disable | Native disable (only explicit opt-in redirection maintenance switch) |
| POST /api/nginx/redirection-hosts/{id}/enable | Native enable (only confirmed restoration via the redirection maintenance switch) |

Read permissions suffice by default. Optional control is restricted to v2.17.1 and requires manage access for the specific resource type. The activation endpoint must return JSON boolean true followed by a matching resource readback. Writes are never retried automatically: an error can occur after a database change. The integration stores its ownership journal before mutations; ambiguous disable outcomes never authorize automatic enable. Creation, target identity, and modification evidence guard restoration, but concurrent edits (including same-timestamp changes) cannot be ruled out by the API. Two-factor challenges are explicitly rejected until the interactive authentication flow is implemented; no bypass is provided.

HTTPS with certificate verification is required by default. Local HTTP requires an explicit opt-in and does not encrypt credentials or tokens. Redirects are rejected. The caller owns the HTTP session; the client uses a timeout and serializes requests.

## Data semantics

- A proxy host's `enabled` is its configured state. `meta.nginx_online` is NPM-reported nginx configuration status, not proof of connectivity to the forwarded service. NPM can retain that flag after deactivation. The shared online count includes only hosts with both flags true; either false excludes the host, and an unresolved possible online host makes the count unknown. The per-host configuration-status sensor retains the raw NPM flag.
- Missing values remain unknown. A numeric certificate ID of zero is explicitly different from an absent ID.
- Certificates only retain ID, name, domain list, provider and expiry. Raw certificate `meta`, private keys, DNS credentials and arbitrary NPM nginx error messages are not retained in models.
- IDs come from NPM and are scoped by the Home Assistant config entry and resource type. Domain names and forwarding addresses may change without changing identity.
- Lists must be valid JSON arrays with well-formed resource records and unique IDs. An empty successful list and a failed request are distinct. However, a successful list is not proof of a user's visibility over all resources; ownership and permission filtering must be considered before cleanup.
- Certificate expiry accepts explicit time zones and the exact database format `YYYY-MM-DD HH:MM:SS`. NPM 2.17.1 writes UTC. The [NPMplus certificate writer](https://github.com/ZoeyVid/NPMplus/blob/2026-12-19-r1/backend/internal/certificate.js) formats local container time with Day.js, verified against the actual GMT certificate expiry in a Europe/Berlin container. The NPMplus health API does not expose the container's TZ, so configure it per instance as an IANA zone; do not assume the Home Assistant zone. Naive SQL expiry is unknown until configured, and ambiguous or nonexistent DST local times remain unknown. Other ambiguous timestamp formats (including timezone-less ISO with a `T`) remain rejected; token timestamp validation is unchanged.
- Certificate permissions, authentication, invalid response, server errors and transport failures are distinct. Optional cleanup is enabled explicitly. On NPM v2.17.1, the account visibility and view/manage rights must match before and after the inventory; two complete successful observations from the same user must confirm absence, separated by one polling interval. Failed or restricted observations reset the evidence. Only integration-owned HA resource devices are eligible. No NPM write is performed.

## Not in this phase

No interactive two-factor flow or stable release. Live validation of optional NPM control is pending.

## Redirection hosts (development)

The [NPM 2.17.1 redirection schema](https://github.com/NginxProxyManager/nginx-proxy-manager/blob/v2.17.1/backend/schema/components/redirection-host-object.json) specifies `forward_domain_name`, `forward_scheme` (`auto`, `http`, `https`), `forward_http_code` (300–308), `preserve_path`, enabled, certificate and configuration status. Only these allowlisted fields, resource ID and domains are retained. The list is optional: denied/failed inventory is unknown, not empty, and never authorizes registry cleanup. Existing proxy/certificate monitoring continues. Redirection identities are scoped independently even for matching numeric IDs.

Opt-in redirection checks use an unauthenticated HEAD on the primary literal source domain at `/`, with certificate verification, no cookies and no redirect following. The configured status and expected absolute Location must both match. `auto` follows the source protocol; expected root path is appended only when configured. Missing/unsupported destinations and disabled hosts are not probed. No returned Location, response body or redirect target connectivity is collected. Root check does not verify arbitrary paths or additional aliases. Redirection history uses the shared bounded hourly aggregation and independent per-instance storage, measuring correctness of status and destination, not upstream availability. Maintenance, inventory loss and skipped checks break continuity; target changes start a new series. Redirection checks also contribute to central health; automatic cleanup retains its existing scope. A native redirection maintenance switch uses independent policy and transaction storage. Optional coupling uses the [NPM 2.17.1 native redirection routes](https://github.com/NginxProxyManager/nginx-proxy-manager/blob/v2.17.1/backend/routes/nginx/redirection_hosts.js); local pause never writes to NPM, and coupled switch actions require verified activation acknowledgement and revision safeguards. Redirection identity includes the creation event, owner, source/target, HTTP code, path behavior, certificate and configuration flags/advanced config digest. Paused hosts are excluded from checks and raw check counts; actual activation and NPM online counts are unchanged by local pause.

### Streams

NPM 2.17.1 [stream routes](https://github.com/NginxProxyManager/nginx-proxy-manager/blob/v2.17.1/backend/routes/nginx/streams.js) and [stream schema](https://github.com/NginxProxyManager/nginx-proxy-manager/blob/v2.17.1/backend/schema/components/stream-object.json) define these independent endpoints:

| Endpoint | Purpose |
| --- | --- |
| GET /api/nginx/streams | Visible stream inventory; optional, no cleanup authority |
| GET /api/nginx/streams/{id} | Exact identity, creation, configuration and revision readback |
| POST /api/nginx/streams/{id}/disable | Explicit opt-in coupled maintenance |
| POST /api/nginx/streams/{id}/enable | Explicit restoration of owned activation |

Only validated stream IDs, ports, forwarding host, TCP/UDP flags, enabled/nginx status and certificate ID are exposed. Creation timestamp, owner and configuration form a private digest; modified timestamp guards restoration. Authentication failures, incomplete identity, conflicting revision or unacknowledged writes fail safely without write retry. A separate journal and settings namespace isolate same-ID resources. TCP observation connects only to the configured incoming port on the configured listener address (default API host) and separately to the TCP destination. No HTTP, TLS handshake or UDP packet is sent. Statistics describe listener TCP connectivity, not forwarding correctness.


## 404 hosts

The [NPM 2.17.1 404 host schema](https://github.com/NginxProxyManager/nginx-proxy-manager/blob/v2.17.1/backend/schema/components/dead-host-object.json), [routes](https://github.com/NginxProxyManager/nginx-proxy-manager/blob/v2.17.1/backend/routes/nginx/dead_hosts.js) and default [nginx template](https://github.com/NginxProxyManager/nginx-proxy-manager/blob/v2.17.1/backend/templates/dead_host.conf) establish the following resource-specific contract:

| Endpoint | Purpose |
| --- | --- |
| GET /api/nginx/dead-hosts | Visible 404 host inventory (dead_hosts view permission) |
| GET /api/nginx/dead-hosts/{id} | Exact identity, creation, configuration and revision readback |
| POST /api/nginx/dead-hosts/{id}/disable | Explicit opt-in coupled maintenance |
| POST /api/nginx/dead-hosts/{id}/enable | Explicit restoration of owned activation |

Only allowlisted ID, domains, enabled, nginx status, certificate ID and SSL forced flag are exposed. A configuration/creation/owner digest includes HSTS, HTTP/2 and advanced configuration for safe readback comparison; private values are never exported. Modified timestamp guards restoration. The independent settings, journal and history namespaces cannot collide with proxy, redirect or stream resource IDs. Optional inventory failure is unknown and supplies no cleanup authority.

Opt-in HEAD checks use the primary literal source domain at the root with HTTPS when a certificate is configured, otherwise HTTP; no redirect, authentication, cookies or response body. Exact status 404 is expected by the default NPM template. Any other status or connection failure is a failed check; status and latency are recorded only when observed. A matching status does not establish which server block responded, particularly with a fallback/custom configuration. Disabled/paused/unsupported hosts are not probed, stale observations are rejected and missing measurements interrupt continuity. The independent history and dashboard use backend-owned counts and statistics; 404-host observations also contribute to central health.

## NPMplus (experimental)

Reference: https://github.com/ZoeyVid/NPMplus/tree/2026-12-19-r1.
The public health endpoint returns a string version and boolean password/OIDC
capabilities instead of the upstream numeric version structure. Password login
and refresh return the expiry in JSON and the signed `__Host-Http-token` in
a secure, HTTP-only host cookie; bearer authorization is not used. Only the
same HTTPS origin receives that cookie, stored in the API instance rather than
the shared HTTP session. Redirects are rejected. An explicit cleared-cookie
403 or 401 can trigger one read-only reauthentication; permission denials do
not. Standard TLS verification or an explicitly verified SHA-256 certificate
pin is required. The product is bound to the config entry; a different server
product must be added separately.

Inventory endpoints are shared. NPMplus proxy schemes, redirection scheme
`$scheme`, numeric string stream ports, listener ranges and dynamic target
ports are normalized without inventing connectivity. Coupled activation
writes and automatic HA registry cleanup are not supported for NPMplus until
validated with a real installation. Local maintenance continues to work.


## Explicit certificate renewal (development)

The verified route contracts are
[NPM 2.17.1](https://github.com/NginxProxyManager/nginx-proxy-manager/blob/v2.17.1/backend/routes/nginx/certificates.js)
and
[NPMplus 2026-12-19-r1](https://github.com/ZoeyVid/NPMplus/blob/2026-12-19-r1/backend/routes/nginx/certificates.js).
The latter reports the exact full API version `2026-12-19-r1-2587d0b-2.15.1`,
not just the container release tag. The allowlist matches this exact build;
other hashes, release tags and base versions remain blocked. NPMplus also
requires a confirmed container time zone for renewal.

| Endpoint | Purpose |
| --- | --- |
| GET /api/ | Fresh server product and supported version |
| GET /api/users/me?expand=permissions | Positive evidence of certificate manage access or admin role |
| GET /api/nginx/certificates/{id} | Exact visible certificate identity and observed expiry before/after action |
| POST /api/nginx/certificates/{id}/renew | Explicit administrator-confirmed renewal, one attempt |

The native route uses a 15-minute timeout and returns a certificate object
(not a boolean). The client permits 910 seconds for the POST while independent
inventory reads continue. Only an allowlisted Certbot certificate
(`provider == "letsencrypt"`) with complete domain and expiry metadata can
be renewed. The service is disabled unless explicitly enabled for the entry
and requires an authenticated HA admin, a fresh confirmation token derived
from the displayed certificate metadata and a confirmation flag. The
server's exact GET must match the selected observation before the POST.
The returned identity and expiry must match a new resource readback;
expiry need not increase. A refresh obtains the authoritative inventory.
No raw response, certificate key or arbitrary API error body is exported.
Ambiguous failures are not retried. NPMplus uses only the existing
origin-bound HTTPS session cookie, with an additional explicit revocation
acknowledgement; see its
[renew implementation](https://github.com/ZoeyVid/NPMplus/blob/2026-12-19-r1/backend/internal/certificate.js).
That implementation can revoke the previous certificate before forcing
a new issuance. The tested NPMplus release additionally omits the nginx reload
after manual renewal, including renewal through its own web UI. See
[upstream issue #4244](https://github.com/ZoeyVid/NPMplus/issues/4244). The fix
exists in upstream develop but is not in this tested release. NPMplus renewal
remains experimental; do not use it for active production certificates on
this build. The integration does not perform a reload.
These permissions are independent of activation controls and registry cleanup.

Both supported builds have completed manual renewal through Home Assistant
using isolated Pebble test instances. The
[validation report](certificate-renewal-validation.md) records the versions,
observed expiry/readback results, independent NPMplus OpenSSL verification,
and limitations. The tested route confirms renewal and metadata, not
certificate deployment to an active HTTPS listener. The active NPMplus listener
was independently verified to continue serving the old certificate until an
explicit nginx reload.
