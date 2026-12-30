# API contract (NPM v2.17.1)

The first foundation follows the upstream [API schema](https://github.com/NginxProxyManager/nginx-proxy-manager/tree/v2.17.1/backend/schema), not the appearance of the NPM web UI.

| Endpoint | Purpose |
| --- | --- |
| GET /api/ | Public API status, setup flag and version |
| POST /api/tokens | Authenticate with identity and secret |
| GET /api/tokens | Refresh an existing bearer token |
| GET /api/nginx/proxy-hosts | Visible configured proxy hosts (`proxy_hosts.view`) |
| GET /api/nginx/certificates | Visible certificate metadata (`certificates.view`) |
| GET /api/users/me?expand=permissions | Positive evidence of the current account's visibility and resource view rights (only when cleanup is enabled) |

Only authentication uses POST; no write/control API is exposed. Use a dedicated NPM user with the necessary read permissions. Two-factor challenges are explicitly rejected until the interactive authentication flow is implemented; no bypass is provided.

HTTPS with certificate verification is required by default. Local HTTP requires an explicit opt-in and does not encrypt credentials or tokens. Redirects are rejected. The caller owns the HTTP session; the client uses a timeout and serializes requests.

## Data semantics

- A proxy host's `enabled` is its configured state. `meta.nginx_online` is NPM-reported nginx configuration status, not proof of connectivity to the forwarded service.
- Missing values remain unknown. A numeric certificate ID of zero is explicitly different from an absent ID.
- Certificates only retain ID, name, domain list, provider and expiry. Raw certificate `meta`, private keys, DNS credentials and arbitrary NPM nginx error messages are not retained in models.
- IDs come from NPM and are scoped by the Home Assistant config entry and resource type. Domain names and forwarding addresses may change without changing identity.
- Lists must be valid JSON arrays with well-formed resource records and unique IDs. An empty successful list and a failed request are distinct. However, a successful list is not proof of a user's visibility over all resources; ownership and permission filtering must be considered before cleanup.
- For certificates, explicitly time-zoned timestamps are accepted; ambiguous time zones are not guessed.
- Certificate permissions, authentication, invalid response, server errors and transport failures are distinct. Optional cleanup is enabled explicitly. On NPM v2.17.1, the account visibility and view/manage rights must match before and after the inventory; two complete successful observations from the same user must confirm absence, separated by one polling interval. Failed or restricted observations reset the evidence. Only integration-owned HA resource devices are eligible. No NPM write is performed.

## Not in this phase

No live probing, proxy controls, interactive two-factor flow or stable release. Actual deployment validation is pending.
