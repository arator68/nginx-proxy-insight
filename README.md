# Nginx Proxy Insight

Independent Home Assistant integration for read-only monitoring of Nginx Proxy Manager.

**Development test only.** No stable release or HACS listing has been published. Development packages are built by validation; explicitly requested pre-releases are published only after CI passes. Test on a non-production Home Assistant instance before relying on it.

## Features

- Native config flow, reauthentication and reconfiguration for the same NPM server.
- API status/version, visible proxy host and certificate counts.
- One device for each visible proxy host and SSL certificate, discovered automatically.
- Reported enabled and nginx configuration status, primary domain, forwarding host/port/scheme, certificate ID, certificate provider and expiry.
- Stable HA entity and device identities scoped to the config entry and resource ID.
- Central polling every 60 seconds, native English and German translations and allowlisted diagnostics.
- Optional automatic removal after confirmed full visibility and two complete observations, separated by a polling interval. For now, this is limited to the NPM v2.17.1 API verified against upstream source. No deletion after a failed, partial or restricted observation.

NPM's reported nginx configuration state does **not** prove that an upstream service is reachable. The integration does not probe upstream services or change NPM configuration.

## Setup

Home Assistant Core 2026.10.4 or newer (development tests currently run on 2026.10.4). The target NPM API is v2.17.1; real NPM testing is still required.

For Marketplace testing, add `https://github.com/arator68/nginx-proxy-insight` as a custom integration repository and select the development pre-release, if available. A Marketplace catalog listing is not required. If the first repository registration does not accept a pre-release-only repository, use the manual test package until repository registration is resolved.

For manual testing, extract the validated workflow artifact's `nginx_proxy_insight.zip` into `custom_components/nginx_proxy_insight`, restart HA, then add Nginx Proxy Insight under Devices & services.

Enter the NPM **server origin**, not a proxy host or path. Prefer HTTPS with a trusted certificate. HTTP requires explicit opt-in because it exposes credentials and tokens in transit. Use a dedicated NPM user with proxy-host read permissions; certificate monitoring also needs certificate read permission. Two-factor authentication is not yet supported; it is not bypassed.

Automatic cleanup is disabled by default; enabling it permits HA device/entity registry removal only after the documented completeness checks succeed. The integration does not delete anything on NPM itself. Disabled HA devices and unconfirmed resources are retained. A different NPM server must be configured as a new entry to preserve identity boundaries.

## Development

Changes go through a dedicated feature or fix branch and pull request into `develop`. The `main` branch is reserved for explicitly approved releases. Passing tests do not constitute permission to publish.

See [API contract](docs/api-contract.md) and [development rules](CONTRIBUTING.md). The project uses the MIT license. The pinned development harness runs real Home Assistant Core with mocked NPM API responses plus independent mock HTTP tests.
