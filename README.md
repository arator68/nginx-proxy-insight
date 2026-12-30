# Nginx Proxy Insight

Independent Home Assistant integration for read-only monitoring of Nginx Proxy Manager.

**Development test only.** No stable release or HACS listing has been published. Development packages are built by validation; explicitly requested pre-releases are published only after CI passes. Test on a non-production Home Assistant instance before relying on it.

## Features

- Native config flow, reauthentication and reconfiguration for the same NPM server.
- API status/version, visible proxy host and certificate counts.
- One device for each visible proxy host and SSL certificate, discovered automatically.
- Reported enabled and nginx configuration status, primary domain, forwarding host/port/scheme, certificate ID, certificate provider and expiry.
- Stable HA entity and device identities scoped to the config entry and resource ID.
- Central polling every 60 seconds, native German, English, Dutch, Italian, French, Polish and Spanish translations and allowlisted diagnostics.
- Optional automatic removal after confirmed full visibility and two complete observations, separated by a polling interval. For now, this is limited to the NPM v2.17.1 API verified against upstream source. No deletion after a failed, partial or restricted observation.

NPM's reported nginx configuration state does **not** prove that an upstream service is reachable. Optional active reachability checks are separate from reported configuration flags. The integration does not change NPM configuration.

## Setup

Home Assistant Core 2026.10.4 or newer (development tests currently run on 2026.10.4). The target NPM API is v2.17.1; installation, inventory reading, active reachability and backend failure/recovery were tested against this version. Other server versions still require testing.

For Marketplace testing, add `https://github.com/arator68/nginx-proxy-insight` as a custom integration repository and select the development pre-release, if available. A Marketplace catalog listing is not required. If the first repository registration does not accept a pre-release-only repository, use the manual test package until repository registration is resolved.

For manual testing, extract the validated workflow artifact's `nginx_proxy_insight.zip` into `custom_components/nginx_proxy_insight`, restart HA, then add Nginx Proxy Insight under Devices & services.

Enter the NPM **server origin**, not a proxy host or path. Prefer HTTPS with a trusted certificate. HTTP requires explicit opt-in because it exposes credentials and tokens in transit. Use a dedicated NPM user with proxy-host read permissions; certificate monitoring also needs certificate read permission. Two-factor authentication is not yet supported; it is not bypassed.

Automatic cleanup is disabled by default; enabling it permits HA device/entity registry removal only after the documented completeness checks succeed. The integration does not delete anything on NPM itself. Disabled HA devices and unconfirmed resources are retained. A different NPM server must be configured as a new entry to preserve identity boundaries.

## Development

Changes go through a dedicated feature or fix branch and pull request into `develop`. The `main` branch is reserved for explicitly approved releases. Passing tests do not constitute permission to publish.

See [API contract](docs/api-contract.md) and [development rules](CONTRIBUTING.md). The project uses the MIT license. The pinned development harness runs real Home Assistant Core with mocked NPM API responses plus independent mock HTTP tests.

### Optional active reachability monitoring

Open the integration's options (Configure) to enable active checks and set their
interval (30–3600 seconds, default 60). They are off by default, including for
existing entries. Enable only for trusted NPM instances and destinations that
you manage; checks originate from the Home Assistant network.

- The primary configured domain is checked using an unauthenticated HEAD request
  to its root, HTTPS when a certificate ID is assigned and HTTP otherwise.
  Redirects are not followed, TLS certificates are verified, and response bodies
  are not read. A 2xx, 3xx or 4xx response indicates HTTP connectivity without a
  server error (including access-denied or method-not-allowed responses); a 5xx
  response, DNS/connection/TLS error or timeout does not. This does not prove a
  particular application or redirect destination is healthy.
- A separate TCP connection to the configured forwarding host and port tests
  reachability from HA, not from the NPM container. Docker-only names, firewall
  rules or different network routes can therefore produce different results.
  No application data is sent to the target.
- Each host has HTTP connectivity, target TCP connectivity, HTTP status code
  and response time to headers. Disabled hosts, missing/malformed destinations,
  and checks that have not completed have unknown values rather than fabricated
  zeros. Central counts distinguish reachable, failed, and unverified hosts.
- Checks run independently of the 60-second API update schedule, with up to
  four hosts concurrently, five-second connection/request timeouts and a
  20-second round budget. Large inventories rotate priority across rounds.
  Results are not used to modify NPM, infer inventory completeness or delete
  devices. Config changes invalidate earlier observations of changed targets.

### Nginx Proxy Insight dashboard card

The integration registers its read-only Lovelace card resource automatically in
storage-managed dashboards. If your resources are managed manually (YAML), add
`/nginx_proxy_insight/nginx-proxy-insight-card.js` as a JavaScript module.
After updating, reload the browser frontend if needed. Add **Nginx Proxy Insight**
in the dashboard card picker, or use:

```yaml
type: custom:nginx-proxy-insight-card
show_hosts: true
show_certificates: true
appearance: home_assistant
```

With a single instance the card selects the dashboard overview sensor
automatically. For multiple instances, select the desired sensor in the visual
editor or set `entity` to its actual entity ID. Optional `title`,
`show_hosts`, `show_certificates`, and `appearance` customize presentation.
By default (`appearance: home_assistant` or omitted), the card inherits the
active Home Assistant theme, including light/dark mode, card surface, border,
typography, and semantic status colors. Theme changes apply via CSS without
reloading or recalculating monitoring data. Select **Insight** in the visual
editor (or set `appearance: insight`) to retain the original blue/turquoise
gradient. The compact layout and host details are the same in both styles.
Proxy hosts are initially collapsed; the summary displays HTTP reachability,
status code and response time. Open a host to inspect all details. Expansion
state is retained during live data updates, separately for each NPM instance.
The card follows the Home Assistant user interface language (de, en, nl, it,
fr, pl, es; fallback English), with localized dates and numbers. It shows only
the backend's latest inventory and observations; it makes no requests to NPM.
A diagnostic dashboard overview sensor exposes the allowlisted data via normal
Home Assistant entity permissions. The detailed overview attribute is excluded
from Recorder; the card does not store a second history. No existing entities
are renamed or removed. Active checks remain opt-in; certificate monitoring follows the existing integration settings.


### Observed HTTP history

With active checks enabled, Nginx Proxy Insight maintains its own bounded
30-day history per NPM instance, starting with the first check after installation.
No extra requests, Recorder dependency, or backfilled uptime values are used.
Each checked target retains up to 720 hourly UTC buckets (including the current
partial hour). The 24-hour, 7-day and 30-day windows use this hourly resolution.
A target change starts a new measurement series; historical values are not
attributed to a different destination. Inactive hosts' old buckets expire
during active monitoring. Removing an integration instance removes its history.

- Availability is the percentage of estimated reachable time over **observed**
  time, not over the entire requested period. Consecutive valid measurements
  up to the configured probe interval plus 30 seconds establish an interval;
  the previous measured status is assumed until the next check. Rates are
  unknown until at least one such interval exists. The card displays observed
  duration next to each percentage.
- Disabled hosts, missing checks, failed inventory/API access, restart or reload,
  and long gaps break continuity; these gaps never count as uptime or downtime.
  Outages are observed failure episodes (including a first failure after a
  gap), not a claim about exact real-world outage starts. Duration and outage
  timestamps reflect the checks' resolution. An episode can begin before the
  selected window; its downtime within the window still contributes.
- A 24-hour hourly-average response-time chart shows only measured response
  times (including HTTP error responses); red marks hours with failed checks.
  Missing data is not plotted as zero. HTTP failure, independent target TCP
  failure, and unavailable NPM inventory are distinguished without inferring
  a root cause.
- Native availability sensors for the three windows expose observed coverage;
  24-hour outage count, estimated downtime and last observed outage are also
  available. Existing device and entity IDs are unchanged.
- Aggregate history is saved locally through Home Assistant Storage, with
  delayed writes (up to five minutes), a flush on normal config-entry unload,
  and HA final writes on graceful shutdown. An abrupt crash can lose recent
  unsaved measurements. No credentials, names, response bodies, or raw HTTP
  traffic are stored. Turning off active probes stops collecting history.
