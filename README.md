# Nginx Proxy Insight

**Nginx Proxy Manager monitoring, reverse proxy health and SSL certificate expiry in Home Assistant.**

Nginx Proxy Insight is an independent, open-source custom integration for Nginx Proxy Manager (NPM), with experimental support for NPMplus. It automatically discovers visible proxy hosts, redirection hosts, TCP streams, 404 hosts and SSL certificates and exposes them as Home Assistant devices and entities. The included Lovelace dashboard displays configuration status, optional HTTP/HTTPS and TCP reachability checks, observed availability, response times, incidents and certificate expiry. Monitoring is read-only by default; optional writes require explicit user opt-in.

**Tested target:** Nginx Proxy Manager 2.17.1. NPMplus support is experimental. See the [changelog](CHANGELOG.md) for verified features, scope and remaining limitations. Optional write actions are disabled by default; test them in an isolated environment before enabling them.

**Get started:** [Dashboard screenshots](#dashboard-examples) · [Install via HACS / Marketplace](#setup) · [Development and contribution](#development) · [Releases](https://github.com/arator68/nginx-proxy-insight/releases)

**Deutsch:** Nginx Proxy Insight überwacht Nginx Proxy Manager (NPM) und experimentell NPMplus direkt in Home Assistant. Die Integration zeigt Proxy-Hosts, Weiterleitungen, TCP-Streams, 404-Hosts und SSL-Zertifikate sowie optionale Erreichbarkeitsprüfungen, gemessene Verfügbarkeit und Zertifikatsablaufdaten. Die Überwachung ist standardmäßig schreibgeschützt. Die Oberfläche unterstützt Deutsch und sechs weitere Sprachen; die Installationsanleitung findest du unter [Setup](#setup).

## Features

- Native config flow, reauthentication and reconfiguration for the same NPM server.
- API status/version, visible proxy host and certificate counts.
- One device for each visible proxy host, redirection host, stream, 404 host and monitored SSL certificate, discovered automatically.
- Reported enabled and nginx configuration status, primary domain, forwarding host/port/scheme, certificate ID, certificate provider and expiry. The NPM online count includes only enabled hosts with a positive NPM configuration status.
- Stable HA entity and device identities scoped to the config entry and resource ID.
- Central polling every 60 seconds, native German, English, Dutch, Italian, French, Polish and Spanish translations and allowlisted diagnostics.
- Optional automatic removal after confirmed full visibility and two complete observations, separated by a polling interval. For now, this is limited to the NPM v2.17.1 API verified against upstream source. No deletion after a failed, partial or restricted observation.

NPM's reported nginx configuration state does **not** prove that an upstream service is reachable. Optional active reachability checks are separate from reported configuration flags. The integration is read-only except for explicitly opted-in, user-triggered coupled maintenance activation and manual certificate renewal.

## Dashboard examples

Real observations from a Home Assistant installation with Nginx Proxy Manager 2.17.1, using the **Insight** appearance. Hostnames, API and target addresses, and the certificate display name have been anonymized; the observed measurements and statuses are unchanged. The unreachable TCP test stream is intentional and demonstrates the central health summary.

### Health overview and SSL certificates

![Health overview with one deliberately failed TCP stream and certificate inventory](docs/screenshots/health-certificates.webp)

### Proxy hosts

![Proxy host summary and HTTP or HTTPS reachability](docs/screenshots/proxy-hosts.webp)

![Expanded proxy host with target reachability, HTTP availability, outages, downtime and hourly response times](docs/screenshots/proxy-detail.webp)

### Redirection hosts

![Independent redirection-host status and observed redirect](docs/screenshots/redirection-hosts.webp)

![Expanded redirection host with expected HTTP status, observed availability and hourly response times](docs/screenshots/redirection-detail.webp)

### Streams

![TCP stream monitoring showing an intentional unreachable listener](docs/screenshots/streams.webp)

![Expanded TCP stream with listener and target reachability, availability statistics and connection-time history](docs/screenshots/stream-detail.webp)

### 404 hosts

![404 host overview showing a correct HTTP 404 response](docs/screenshots/404-hosts.webp)

![Expanded 404 host with expected response, availability statistics and hourly response times](docs/screenshots/404-detail.webp)

## Setup

Home Assistant Core 2026.10.4 or newer (development tests currently run on 2026.10.4). The target NPM API is v2.17.1; installation, inventory reading, active reachability and backend failure/recovery were tested against this version. Other server versions still require testing.

**HACS / Marketplace:** Add `https://github.com/arator68/nginx-proxy-insight` as a custom repository in the Integration category. Select an available stable release from [Releases](https://github.com/arator68/nginx-proxy-insight/releases), install it and restart Home Assistant. A catalog listing is not required. Development pre-releases are for testing only.

**Manual installation:** Extract the `nginx_proxy_insight.zip` asset from an available release into `custom_components/nginx_proxy_insight`, restart Home Assistant, then add Nginx Proxy Insight under Devices & services.

Enter the NPM **server origin**, not a proxy host or path. Prefer HTTPS with a trusted certificate. HTTP requires explicit opt-in because it exposes credentials and tokens in transit. Use a dedicated NPM user with proxy-host read permissions; certificate monitoring also needs certificate read permission. Two-factor authentication is not yet supported; it is not bypassed.

Certificate expiry supports both timezone-aware API timestamps and NPM's
UTC database date format, including imported custom certificates. Calendar
times are localized by Home Assistant; the original reported certificate names
and provider are retained without inferring domains from their labels.


Automatic cleanup is disabled by default; enabling it permits HA device/entity registry removal only after the documented completeness checks succeed. The integration does not delete anything on NPM itself. Disabled HA devices and unconfirmed resources are retained. A different NPM server must be configured as a new entry to preserve identity boundaries.

### Optional manual certificate renewal

For NPMplus, first configure **Certificate time zone** with the container's
actual IANA TZ (e.g. `Europe/Berlin`). Naive certificate expiry remains unknown
until the zone is confirmed. NPM continues to interpret its SQL expiry as UTC.

Under **Configure → Certificate renewal**, enable **manual certificate renewal**
for the selected instance (off by default). Only Home Assistant administrators
can request a renewal, and the NPM account must have certificate management
permission or the admin role. Only visible, complete Certbot-managed
(`letsencrypt`) certificates have a renewal button in the SSL certificates
section. Imported certificates, mkcert and NPMplus mTLS certificates are not
renewable through this action.

The API contract is restricted to NPM 2.17.1 and the exact NPMplus API build
version `2026-12-19-r1-2587d0b-2.15.1` (release 2026-12-19-r1). NPMplus
support for the action is **experimental**: that version may revoke the
existing certificate before requesting the new one. In this release, manual
renewal also leaves nginx serving the previous certificate until a reload
([upstream issue #4244](https://github.com/ZoeyVid/NPMplus/issues/4244), fixed in
upstream develop but not in the tested stable release). HTTPS access may be
interrupted even if the renewal is confirmed. Do not use this action for active
production certificates on this NPMplus build. The card requires explicit
acknowledgement of both risks; the integration does not reload nginx.
Do not use the test CA in production. In particular, renewing the certificate
that secures the management API can affect access or invalidate an explicit pin.

The button confirms the selected instance and current certificate, shows the
operation state and refreshes the inventory immediately after completion.
NPM can take up to 15 minutes. A renewed certificate's reported expiry may
move backward or remain the same; the actual response and exact readback are
used instead of assuming a longer lifetime. The result does not prove that
nginx is serving the new certificate. No automatic renewal, deletion,
download, private key access, or automatic write retry is performed. If the
result is unconfirmed, check the NPM interface and logs before retrying.
Concurrent renewals and coupled activation writes from this integration are
blocked within the instance while the action is in progress; this does not
lock out the NPM web UI, scheduler or another client.

Manual renewal through Home Assistant has been verified with NPM 2.17.1
(`0.1.0-dev.27`) and NPMplus
`2026-12-19-r1-2587d0b-2.15.1` (`0.1.0-dev.29`) using isolated Pebble
test instances. The NPMplus expiry was independently checked with OpenSSL,
including winter/summer time conversion. See the
[certificate renewal validation report](docs/certificate-renewal-validation.md)
for test evidence and remaining limitations. An active NPMplus HTTPS host
continued serving the old certificate after renewal via both Home Assistant
and the native web UI; an isolated manual nginx reload activated the new
certificate. Active NPM HTTPS deployment and public CA/DNS-01 validation
remain untested. NPMplus renewal remains experimental.

## Development

Changes go through a dedicated feature or fix branch and pull request into `develop`. The `main` branch is reserved for explicitly approved releases. Passing tests do not constitute permission to publish.

See [API contract](docs/api-contract.md) and [development rules](CONTRIBUTING.md). The project uses the MIT license. The pinned development harness runs real Home Assistant Core with mocked NPM API responses plus independent mock HTTP tests.

### Optional active reachability monitoring

Open the integration's options (Configure → Global defaults) to enable active checks and set their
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
- For a private CA (for example mkcert on a local network), open the integration's
  options and choose **HTTPS trust settings**. Paste the public CA PEM (for mkcert,
  the contents of `rootCA.pem`, never `rootCA-key.pem` or the server certificate).
  The CA is trusted only for this instance's proxy, redirection and 404 HTTPS
  checks. The system trust store and hostname/certificate verification remain
  active. Clear the field to remove the additional CA. NPM API authentication,
  API TLS settings and TCP stream checks are unchanged.
- HTTPS verification errors are failed secure checks, not proof that the upstream
  service is offline. The dashboard identifies untrusted CAs, expired/not-yet-valid
  certificates, hostname mismatches and other TLS failures. When available, names
  from certificate inventory are displayed instead of only their numeric IDs.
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

The integration registers its Lovelace card resource automatically in
storage-managed dashboards. If your resources are managed manually (YAML), add
`/nginx_proxy_insight/nginx-proxy-insight-card.js` as a JavaScript module.
After updating, reload the browser frontend if needed. Add **Nginx Proxy Insight**
in the dashboard card picker, or use:

```yaml
type: custom:nginx-proxy-insight-card
appearance: home_assistant
show_header: true
show_summary: true
show_health: true
show_incidents: true
show_hosts: true
show_certificates: true
show_redirection_summary: false
show_redirection_hosts: false
show_stream_summary: false
show_streams: false
show_dead_host_summary: false
show_dead_hosts: false
```

With a single instance the card selects the dashboard overview sensor
automatically. For multiple instances, select the desired sensor in the visual
editor or set `entity` to its actual entity ID. Optional `title` and `appearance` customize presentation. Under **Visible
sections** in the visual editor, the header (title/API status/version),
summary counters, health summary, incidents and their history, proxy hosts,
SSL certificates, redirection summary/list, stream summary/list and 404 host summary/list can be independently switched on or off. The six original
sections default to on; the six additional sections default to off, preserving existing card configurations. You can
place several cards for the same NPM instance on a dashboard, each with its
own section selection, title, appearance and expanded details. For example,
use a dedicated proxy host list:

```yaml
type: custom:nginx-proxy-insight-card
show_header: false
show_summary: false
show_health: false
show_incidents: false
show_hosts: true
show_certificates: false
```

Show the health summary without incident details with only `show_health`
enabled, or the incident list alone with only `show_incidents` enabled.
If both are shown, they share the same health panel. If no sections are
enabled, the card asks you to select at least one. Unavailable inventory still
shows an explicit status instead of stale results. These settings affect only
the individual dashboard card, not monitoring, incident collection or HA
entities. Changes in hidden data do not rebuild unrelated visible sections.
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

### Central health overview

The native **Health overview** sensor and its dashboard section summarize all
four resource types: proxy hosts, redirection hosts, TCP streams and 404 hosts.
Each resource is counted once. Confirmed failures have priority over warnings,
followed by incomplete checks. Proxy HTTP failures, incorrect redirections
(status or destination), failed stream listener TCP checks and incorrect 404
responses are problems. Independent destination TCP failures and slow
successful responses/connections are warnings.

The NPM API/inventory has its own status and does not imply failed hosts; their
current counts become unknown. If only some resource inventories are unavailable,
the totals include only known resources and the overall state cannot be healthy.
Active resources without enabled or supported probes are explicitly unchecked;
UDP and stream forwarding/TLS functionality are not inferred from a TCP handshake.

Configure the slow-response threshold in the integration options (default
1000 ms, 0 disables latency warnings). Only successful HTTP checks and TCP
listener connections above the threshold count as slow; failed checks do not
create latency warnings. No additional network probes are required.

Use Configure → Global defaults to set the required number of consecutive failed
checks (1–10, default 1 for compatibility). Each resource type uses its own
fresh measurement sequence. Missing samples, long gaps, changed targets and
restarts reset unconfirmed streaks. Raw counts and observed statistics continue
to show every measurement immediately. A confirmed problem/warning is not the
same as a raw failed check. The incident starts at the first check of the
confirming consecutive series. Non-proxy resources use the global defaults.

Use Configure → Configure a proxy host to choose a current proxy host by its
stable NPM ID. Each host can override the default response threshold (-1 means
inherit, 0 disables latency warnings) and number of failed checks (0 means
inherit). Each enabled proxy host is monitored whenever global active checks
are enabled, except while maintenance mode is active. Maintenance suspends
HTTP/TCP probes and incident alerts; by default it does not change NPM.
Maintenance persists until explicitly turned off. Existing measurements remain
historical; paused time is never counted as uptime or downtime, and ending
monitoring does not mean recovery. Global probes must still be enabled for any
per-host policy to take effect. Settings are saved per NPM instance, persist
across reloads and renames, and can be reset by switching maintenance off,
disabling optional coupling and selecting both inherited values. The retired
per-host monitoring flag is ignored after upgrading: previously excluded hosts
resume checks unless they are disabled in NPM, in maintenance, or global active
checks are off. Other settings, history and entity IDs are retained.

The native **Maintenance mode** switch on each proxy host device is the only
control for starting and ending maintenance. The per-host configuration only
sets the alert thresholds and optional NPM coupling; saving it preserves the
current maintenance state. All four resource types use the same separation.
The device switch can be controlled with standard Home Assistant switch actions,
dashboards and automations.
Switching it does not reload the integration. By default it does not request changes from NPM.
The selected host's previous observations and pending failure streak are
invalidated immediately; an already running probe's result is discarded.
Resuming monitoring requires a new measurement on the normal probe schedule.
Other hosts retain their observations and history. The switch is available
for currently visible hosts even when global active monitoring is off.

### Optional NPM-coupled maintenance

In the per-host configuration, enable **Also disable proxy host in NPM during
maintenance** before using the native maintenance switch. This is off by default
and requires NPM 2.17.1 and proxy-host manage permissions. A direct NPM API URL
is recommended; do not control the proxy through which the integration accesses
NPM. The coupled switch pauses monitoring, requests NPM's native disable action
and verifies the actual activation flag. Switching maintenance off restores a
previously enabled host only when this integration confirmed that it disabled it.
A host that was already disabled is not automatically enabled. The native
**Enabled** sensor and raw activation counts reflect NPM's returned state;
maintenance takes precedence in the health overview. Historical statistics are
preserved, and maintenance time is excluded.

Restoration evidence survives restarts. Settings, polling, startup and removal
never automatically change NPM. If a write or readback fails or the proxy changes
while paused, the switch reports an error and may remain in maintenance. Check
NPM directly; if ownership is uncertain, manually verify and restore the
intended activation state before switching maintenance off. Avoid concurrent
edits to the same host: NPM does not offer a conditional activation operation.
End coupled maintenance before removing the integration. This disables only
the NPM proxy entry, not the upstream container or actual service, and does not
provide a custom maintenance page.

Every monitored resource type exposes a native **Host health** enum and **Confirmed
warning** / **Confirmed outage** binary sensors. They are intended for
automations rather than the instantaneous raw connectivity sensors. Paused,
disabled or unverified conditions are unknown, not a confirmed recovery.
A TCP or latency warning can coexist with a confirmed outage. The
card keeps its existing sections and compact layout.

The state (`healthy`, `warning`, `problem`, `unverified`,
`monitoring_disabled`, `no_checks`, or `inventory_unavailable`) and the
numeric `problem_hosts`, `warning_hosts`, `healthy_hosts`,
`unverified_hosts`, `disabled_hosts`, `monitoring_disabled_hosts`, and
`maintenance_hosts` attributes can be used in Home
Assistant automations. Notifications are not sent automatically.

Proxy HTTP failures, incorrect redirections/404 responses, listener TCP failures,
destination TCP warnings, slow responses and inventory failures have
independent incident records. One host may have multiple symptoms without
being double counted in the health overview. The card displays current
incidents, last measured evidence, estimated observed duration and recent
incident history. A successful corresponding check confirms recovery; a
missing check suspends confirmation. Disabling monitoring, losing visibility
of a host, or changing the target, confirmation count or latency criterion ends its monitoring
record without claiming recovery. Paused intervals, reloads and long
measurement gaps do not count toward duration.

Incidents are stored separately per instance using Home Assistant Storage,
with the most recent 50 completed records from the last 30 days and current
unresolved records. The local store includes observed host labels, IDs,
timestamps and measurement evidence, but no credentials or HTTP content.
It starts collecting after this version is installed; there is no historical
backfill. Delayed writes (up to five minutes), normal unload flushes and
graceful shutdown behavior are the same as for HTTP statistics. Removing the
instance removes its health history. Detailed incident data is excluded from
Recorder and never included in exported diagnostics.

### Redirection hosts

The visible redirection inventory is read independently with NPM `redirection_hosts.view` permission. A device per host exposes its configured destination, protocol, expected status, path preservation, activation and NPM configuration state. Enable **Active redirection checks** in the integration's global settings to verify the exact HTTP status and destination from HA without following redirects. This setting defaults to off, independent of proxy active checks. The root path of the primary source domain is tested; arbitrary paths, alternate aliases and destination availability are not tested. Automatic device cleanup is not enabled for this resource type.

Active redirection checks additionally maintain the same observed-time availability, outage, downtime, last outage and 24-hour latency statistics described above. The existing diagnostic sensor descriptions and card history display are reused, with independent storage per resource type and instance. Success means that both the configured HTTP status and destination match; network errors and mismatches are failed checks. Maintenance, disabled hosts, missing inventory, interrupted scans and restarts break continuity without crediting unobserved time. Changing the checked source, expected status, destination, forward scheme or path-preservation behavior starts a new series. History starts with the first real measurement after the upgrade; no previous data is synthesized. The redirect destination itself is not probed.

Every visible redirection host now has its own native **Maintenance mode** switch, even with active checks disabled. By default this pauses only that host’s checks, discards pending observations and preserves its actual NPM activation state. The independent maintenance counter includes paused hosts, which are excluded from correct, failed and unverified counts. Under **Configure → Configure a redirection host**, optionally enable **Also disable redirection host in NPM during maintenance** before turning on the device switch. This requires NPM 2.17.1 and redirection-host manage permissions. The same verified, non-retrying transaction and restoration guards as for proxy hosts apply, with a separate per-resource-type policy and journal. A previously disabled host is not enabled automatically. Local pauses and confirmed restoration ownership persist across restarts. Stop coupled maintenance before removing the integration; do not make concurrent changes to the same host. Host activation is controlled only via the native device switches; the dashboard shows maintenance ahead of disabled/failed status.

Enable `show_redirection_summary: true` for the counters and `show_redirection_hosts: true` for the collapsible host list. They can be enabled independently, including on separate card instances (like the proxy host list). Existing dev.13 configurations using `show_redirections: true` continue to show both sections unless the individual options are explicitly set. The individual sections retain their own counts. Redirection observations also contribute to the central health overview.

For a dedicated redirection host list, use:

```yaml
type: custom:nginx-proxy-insight-card
show_header: false
show_summary: false
show_health: false
show_incidents: false
show_hosts: false
show_certificates: false
show_redirection_summary: false
show_redirection_hosts: true
```

### Streams (TCP / UDP)

Streams are discovered from the independent NPM stream inventory and scoped to their own stable device and entity IDs. Missing permission or inventory is unknown, never empty; existing proxy and redirect data stay independent. A stream device reports the incoming port, forwarding host and port, TCP/UDP configuration, activation, NPM nginx status and certificate ID.

Enable **Active stream TCP checks** in the global settings (off by default). The NPM API URL hostname is the default listener address; set the optional probe address if the stream ports are published on another host. Home Assistant performs a bounded TCP connection to the configured incoming port and independently to the configured TCP destination, without application payload. It measures the listener's connection setup time, not an HTTP response or end-to-end forwarding. A TCP handshake does not verify TLS or a service protocol. UDP-only streams remain unverified; mixed streams measure TCP only and no UDP traffic is sent.

The same 24-hour / 7-day / 30-day observed-time history, outages, downtime, last outage, hourly connection time chart and diagnostic sensors are available for the listener TCP checks. Maintenance, disabled hosts, missing inventory and interrupted observations break continuity. Storage is independent, persists on reload and starts at the first real measurement. Stream observations also contribute to the central health overview.

Every visible stream has a native maintenance switch, independent of active checks. Default is local pause. Configure a stream to optionally couple it to NPM activation; native NPM 2.17.1 enable/disable routes use the same readback, ownership and revision safeguards as the other resource types. A stream using the integration API port cannot be disabled through the switch. Previously disabled streams stay disabled; no automatic cleanup or enable on startup.

Select `show_stream_summary: true` and/or `show_streams: true` independently in the card editor. Both default to off, preserving existing card configurations.


## 404 hosts

NPM 404 hosts are discovered through their own optional inventory with 404-host view permission. Each visible host has a separate HA device with primary domain, domain aliases, activation, NPM nginx status, certificate ID, force-SSL flag and expected HTTP status (404). Unavailable inventory stays unknown, not empty; it never authorizes registry cleanup.

Enable **Active 404 host checks** in the global settings (off by default). Home Assistant sends an unauthenticated HEAD request to the literal primary domain at the root path, using HTTPS if a certificate is configured, otherwise HTTP. TLS certificates are verified, redirects are not followed and no body is read. An actual HTTP 404 is a successful check; other statuses and connection errors are failed checks. A 404 response alone does not establish that the specific NPM host rule responded. NPM configuration status remains separate. Alternate domains and arbitrary paths are not checked.

The same 24-hour, 7-day and 30-day observed-time availability, outages, downtime, last outage and hourly latency chart are available. History is stored independently of all other host types; disabled/paused hosts and missing observations do not accrue measured time. Changing the checked domain or certificate starts a new series. 404-host observations also contribute to the central health and incident summaries.

Every 404 host has a maintenance switch, even with active checks disabled. Local-only pause is the default. In **Configure → Configure a 404 host**, optionally enable NPM coupling (NPM 2.17.1 and 404-host manage permission). The shared transaction and readback safeguards restore only an activation owned by maintenance. No write retries, startup enables, or automatic registry cleanup.

Enable `show_dead_host_summary: true` and/or `show_dead_hosts: true` in the card editor. Both default to off; they can be independently enabled in separate cards.

### Experimental NPMplus support

NPMplus (API contract checked against ZoeyVid/NPMplus 2026-12-19-r1) is
automatically detected when adding a new integration instance. Both products
can be monitored independently. Use the NPMplus **HTTPS administration URL**
(typically HTTPS on port 81) and a password-enabled account with read access.
Use normal trusted TLS certificates or enter the SHA-256 fingerprint of the
administration server's certificate, verified independently before entering it.
An explicit pin must be updated after certificate replacement; TLS verification
cannot be disabled. Interactive 2FA and OIDC-only accounts are not supported.

Proxy hosts, redirections, streams, 404 hosts, certificates and supported active
checks use the existing Home Assistant entities, dashboard and history. Port
ranges are displayed but not scanned, dynamic target ports are not guessed,
and gRPC services are not evaluated using HTTP HEAD. UDP is not actively
checked. Local maintenance pauses monitoring; NPMplus activation writes and
automatic HA device removal are deliberately disabled pending real-server
validation. Existing NPM instances keep their identities and behavior.

## Related Home Assistant project

[FRITZ!Box Network Insight](https://github.com/arator68/fritzbox-network-insight) complements reverse proxy monitoring with local FRITZ!Box and AVM Mesh network discovery, a network topology map, device status and SNMP/LLDP switch monitoring.
