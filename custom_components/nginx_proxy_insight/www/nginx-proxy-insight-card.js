/* NPM overview. All observations and renewal action state come from HA. */
import { language, locale, localize } from "./localize.js";

const TAG = "nginx-proxy-insight-card";
const EDITOR = TAG + "-editor";
const SECTIONS = ["show_header", "show_summary", "show_health", "show_incidents", "show_hosts", "show_certificates", "show_redirection_summary", "show_redirection_hosts", "show_stream_summary", "show_streams", "show_dead_host_summary", "show_dead_hosts"];
const isShown = (config, key) => {
  if (key === "show_stream_summary" || key === "show_streams" || key === "show_dead_host_summary" || key === "show_dead_hosts") return config[key] === true;
  if (key === "show_redirection_summary" || key === "show_redirection_hosts") {
    // dev.13 used one flag for both sections. Explicit new flags take precedence.
    return (config[key] ?? config.show_redirections) === true;
  }
  return config[key] !== false;
};
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
const candidates = (hass) => Object.values(hass?.states ?? {})
  .filter((state) => state.attributes?.nginx_proxy_insight_dashboard === true)
  .sort((a, b) => a.entity_id.localeCompare(b.entity_id));

const STYLES = `
  /* The default delegates the outer surface, outline and shadow to ha-card.
     Theme variables update through CSS inheritance, without re-rendering data. */
  :host { display: block; }
  ha-card {
    --npi-text: var(--primary-text-color, #212121);
    --npi-muted: var(--secondary-text-color, #666);
    --npi-accent: var(--primary-color, #009ac7);
    --npi-number: var(--npi-text);
    --npi-section: var(--npi-text);
    --npi-panel: var(--secondary-background-color, #f5f5f5);
    --npi-border: var(--divider-color, rgba(0, 0, 0, .12));
    --npi-ok: var(--success-color, #43a047);
    --npi-error: var(--error-color, #db4437);
    --npi-warning: var(--warning-color, #c17c00);
    --npi-idle: var(--npi-muted);
    --npi-hover: var(--divider-color, rgba(0, 0, 0, .08));
    --npi-radius: var(--ha-border-radius-md, 8px);
    --npi-heading-size: var(--ha-font-size-xl, 20px);
    --npi-section-size: var(--ha-font-size-l, 16px);
    --npi-number-size: var(--ha-font-size-2xl, 24px);
    --npi-label-size: var(--ha-font-size-s, 12px);
    --npi-small-size: var(--ha-font-size-s, 12px);
    --npi-body-size: var(--ha-font-size-m, 14px);
    --npi-padding: var(--ha-space-4, 16px);
    font-family: var(--ha-font-family-body, inherit);
    color: var(--npi-text);
    overflow: hidden;
  }
  @supports (color: color-mix(in srgb, black, transparent)) {
    ha-card {
      --npi-panel: color-mix(in srgb, var(--npi-text) 4%, transparent);
      --npi-hover: color-mix(in srgb, var(--npi-text) 8%, transparent);
      --npi-ok: color-mix(in srgb, var(--success-color, #43a047) 70%, var(--npi-text));
      --npi-error: color-mix(in srgb, var(--error-color, #db4437) 75%, var(--npi-text));
    }
  }
  /* Explicit opt-in to the original Insight appearance. */
  ha-card.insight {
    --npi-panel: #112b3b; --npi-border: #254759;
    --npi-text: #e2eff7; --npi-muted: #a4bdcc; --npi-accent: #14c8e7;
    --npi-number: var(--npi-accent); --npi-section: var(--npi-accent);
    --npi-ok: #5be3a5; --npi-error: #ff8a87; --npi-warning: #ffc66d; --npi-idle: #b6c8d2;
    --npi-hover: rgba(20, 200, 231, .06); --npi-radius: 9px;
    --npi-heading-size: 19px; --npi-section-size: 15px; --npi-number-size: 22px;
    --npi-label-size: 11px; --npi-small-size: 12px; --npi-body-size: 14px;
    --npi-padding: 14px;
    background: linear-gradient(160deg, #132c3b, #071522);
    border: 1px solid var(--npi-border);
    border-radius: var(--ha-card-border-radius, 16px);
  }
  .content { padding: var(--npi-padding); container-type: inline-size; }
  .heading { display: flex; align-items: flex-start; justify-content: space-between;
    gap: 12px; margin-bottom: 12px; }
  .heading h2 { font-size: var(--npi-heading-size); line-height: 1.3; margin: 0; color: var(--npi-text); }
  .sub { font-size: var(--npi-small-size); line-height: 1.35; color: var(--npi-muted); overflow-wrap: anywhere; }
  .api { text-align: right; white-space: nowrap; }
  .api small { display: block; color: var(--npi-muted); }
  .grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; }
  .tile, .panel { background: var(--npi-panel); border: 1px solid var(--npi-border); border-radius: var(--npi-radius); }
  .tile { display: flex; flex-direction: column; justify-content: space-between; gap: 3px; padding: 8px 9px; min-width: 0; }
  .label { font-size: var(--npi-label-size); font-weight: 500; color: var(--npi-muted); line-height: 1.35; overflow-wrap: anywhere; }
  .number { font-size: var(--npi-number-size); font-weight: 650; color: var(--npi-number); line-height: 1.15; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
  .number.unknown { font-size: var(--npi-body-size); color: var(--npi-muted); }
  .number.good { color: var(--npi-ok); } .number.bad { color: var(--npi-error); }
  .section { margin-top: 14px; }
  .content > .section:first-child { margin-top: 0; }
  .content > .heading:last-child { margin-bottom: 0; }
  h3 { margin: 0 0 9px; font-size: var(--npi-section-size); color: var(--npi-section); }
  .panel { padding: 12px; margin-top: 7px; }
  .host-panel { padding: 0; overflow: hidden; }
  .host-summary { display: grid; grid-template-columns: minmax(0, 1fr) auto 10px;
    grid-template-areas: "name metrics arrow"; align-items: center; gap: 8px;
    padding: 10px 12px; cursor: pointer; list-style: none; user-select: none; }
  .host-summary::-webkit-details-marker { display: none; }
  .host-summary:focus-visible { outline: 2px solid var(--npi-accent); outline-offset: -3px; border-radius: var(--npi-radius); }
  .host-summary:hover { background: var(--npi-hover); }
  .host-name { grid-area: name; }
  .host-metrics { grid-area: metrics; display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 5px 8px; min-width: 0; }
  .summary-http { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
  .http-code, .latency { font-size: var(--npi-small-size); font-weight: 550; white-space: nowrap; font-variant-numeric: tabular-nums; }
  .latency { color: var(--npi-muted); }
  .chevron { grid-area: arrow; justify-self: center; width: 7px; height: 7px;
    border-right: 2px solid var(--npi-muted); border-bottom: 2px solid var(--npi-muted);
    transform: rotate(-45deg); }
  .host-panel[open] .chevron { transform: rotate(45deg); }
  .host-panel[open] .host-summary { border-bottom: 1px solid var(--npi-border); }
  .host-body { padding: 0 12px 12px; }
  .host-body > .sub { margin-top: 10px; }

  .domain { font-size: var(--npi-body-size); font-weight: 650; line-height: 1.35; overflow-wrap: anywhere; min-width: 0; }
  .tag { display: inline-flex; gap: 5px; align-items: center; border: 1px solid currentColor;
    border-radius: 5px; padding: 3px 6px; font-size: var(--npi-label-size); line-height: 1.2; white-space: normal; }
  .tag::before { content: ''; width: 6px; height: 6px; border-radius: 50%; background: currentColor; flex: none; }
  .good { color: var(--npi-ok); } .bad { color: var(--npi-error); } .idle { color: var(--npi-idle); }
  .details { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(105px, 100%), 1fr)); gap: 10px; margin-top: 12px; }
  .redirection-details { grid-template-columns: repeat(auto-fit, minmax(min(170px, 100%), 1fr)); }
  .detail { min-width: 0; }
  .value { display: block; font-size: var(--npi-body-size); font-weight: 550; margin-top: 4px; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
  .hint { margin: 10px 0 0; color: var(--npi-muted); font-size: var(--npi-small-size); line-height: 1.45; }
  .empty { color: var(--npi-muted); font-size: var(--npi-body-size); padding: 16px 0; }
  .history { margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--npi-border); }
  .history h4 { margin: 0 0 8px; font-size: var(--npi-body-size); }
  .history-table { width: 100%; border-collapse: collapse; font-size: var(--npi-small-size); }
  .history-table th, .history-table td { text-align: right; padding: 6px 3px; border-bottom: 1px solid var(--npi-border); overflow-wrap: anywhere; }
  .history-table th:first-child, .history-table td:first-child { text-align: left; }
  .history-table th { color: var(--npi-muted); font-weight: 500; }
  .history-chart { display: grid; grid-template-columns: repeat(24, minmax(0, 1fr)); gap: 2px; height: 66px; align-items: end; border-bottom: 1px solid var(--npi-border); }
  .history-bar { height: 100%; display: flex; align-items: flex-end; justify-content: center; position: relative; }
  .history-bar i { width: 100%; background: var(--npi-accent); min-height: 2px; border-radius: 2px 2px 0 0; }
  .history-bar.failed i { background: var(--npi-error); }
  .history-bar.failed::after { content: ''; position: absolute; width: 100%; height: 3px; bottom: 0; background: var(--npi-error); }
  .history-bar.missing:not(.failed)::after { content: ''; width: 50%; height: 1px; background: var(--npi-muted); opacity: .35; }
  .history-scale { display: flex; justify-content: space-between; gap: 8px; }
  .history-legend { margin-top: 6px; color: var(--npi-muted); font-size: var(--npi-small-size); }
  .health-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
  .health-head h3 { margin: 0; }
  .health-counts { display: flex; flex-wrap: wrap; gap: 4px 12px; margin-top: 9px; font-size: var(--npi-small-size); }
  .health-counts strong { font-variant-numeric: tabular-nums; }
  .warning { color: var(--npi-warning); }
  .health-incident { border-top: 1px solid var(--npi-border); padding-top: 8px; margin-top: 8px; overflow-wrap: anywhere; }
  .health-incident .sub { margin-top: 3px; }
  .health-recent > summary { cursor: pointer; color: var(--npi-muted); font-size: var(--npi-small-size); margin-top: 10px; }
  .certificate-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 12px; }
  .certificate-renew { font: inherit; color: var(--npi-accent); padding: 6px 10px;
    background: transparent; border: 1px solid var(--npi-border); border-radius: 6px; cursor: pointer; }
  .certificate-renew:hover:not(:disabled) { background: var(--npi-hover); }
  .certificate-renew:focus-visible { outline: 2px solid var(--npi-accent); }
  .certificate-renew:disabled { opacity: .55; cursor: default; }
  .renewal-status { font-size: var(--npi-small-size); overflow-wrap: anywhere; }
  .failure { margin-top: 10px; color: var(--npi-error); font-size: var(--npi-small-size); }
  @container (max-width: 410px) {
    .heading { flex-wrap: wrap; }
    .api { text-align: left; }
    .host-summary { grid-template-columns: minmax(0, 1fr) 10px; grid-template-areas: "name arrow" "metrics metrics"; gap: 5px 8px; }
    .host-metrics { justify-content: flex-start; }
  }
  @container (max-width: 360px) { .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
`;

class NginxProxyInsightCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `<style>${STYLES}</style><ha-card><div class="content"></div></ha-card>`;
    this._card = this.shadowRoot.querySelector("ha-card");
    this._content = this.shadowRoot.querySelector(".content");
    this._config = {};
    this._openHosts = new Map();
    this._openHealth = new Map();
    this._renderedEntity = null;
    this._renewalPending = new Map();
    this._renewalError = null;
    this._content.addEventListener("click", (event) => {
      const button = event.target?.closest?.("[data-renew-certificate]");
      if (button && !button.disabled) this._renewCertificate(Number(button.dataset.renewCertificate));
    });
  }
  static getConfigElement() { return document.createElement(EDITOR); }
  static getStubConfig() { return Object.fromEntries(SECTIONS.map((key) => [key, isShown({}, key)])); }
  setConfig(config) {
    this._config = { ...config };
    this._card.classList.toggle("insight", config.appearance === "insight");
    this._render();
  }
  set hass(hass) { this._hass = hass; this._render(); }
  getCardSize() {
    // A presentation-only estimate for masonry layouts, not monitoring data.
    const sizes = [1, 3, 2, 1, 3, 2, 2, 3, 2, 3, 2, 3];
    return Math.max(1, SECTIONS.reduce((total, key, index) => total + (isShown(this._config, key) ? sizes[index] : 0), 0));
  }
  _t(key) { return escapeHtml(localize(this._hass, key)); }
  _text(value) { return value === null || value === undefined || value === "" ? this._t("unknown") : escapeHtml(value); }
  _number(value, decimals = 0) {
    if (typeof value !== "number" || !Number.isFinite(value)) return this._t("unknown");
    try {
      return escapeHtml(new Intl.NumberFormat(locale(this._hass), { maximumFractionDigits: decimals }).format(value));
    } catch { return escapeHtml(value); }
  }
  _date(value) {
    if (typeof value !== "string" || !value) return this._t("unknown");
    const date = new Date(value);
    if (!Number.isFinite(date.valueOf())) return this._t("unknown");
    try {
      return escapeHtml(new Intl.DateTimeFormat(locale(this._hass), {
        dateStyle: "medium", timeStyle: "short", timeZone: this._hass?.config?.time_zone,
      }).format(date));
    } catch { return escapeHtml(date.toISOString()); }
  }
  _tag(value, on, off, unknown = "unknown") {
    const tone = value === true ? "good" : value === false ? "bad" : "idle";
    const key = value === true ? on : value === false ? off : unknown;
    return `<span class="tag ${tone}">${this._t(key)}</span>`;
  }
  _settingTag(value) {
    const key = value === true ? "enabled" : value === false ? "disabled" : "unknown";
    return `<span class="tag ${value === true ? "good" : "idle"}">${this._t(key)}</span>`;
  }
  _detail(key, value, scheme = "http") { return `<div class="detail"><div class="label">${this._protocolText(key, scheme)}</div><span class="value">${value}</span></div>`; }
  _tile(key, count, tone = "") {
    return `<div class="tile" title="${this._t(key)}"><div class="label">${this._t(key + "_short")}</div><div class="number ${count === null || count === undefined ? "unknown" : tone}">${this._number(count)}</div></div>`;
  }
  _rememberOpenHosts() {
    if (!this._renderedEntity) return;
    const rows = [...this._content.querySelectorAll("details[data-host-id]")];
    if (rows.length) {
      const open = new Set(this._openHosts.get(this._renderedEntity) ?? []);
      for (const row of rows) {
        if (row.open) open.add(row.dataset.hostId);
        else open.delete(row.dataset.hostId);
      }
      this._openHosts.set(this._renderedEntity, open);
    }
  }
  _duration(seconds) {
    if (!Number.isFinite(seconds)) return this._t("unknown");
    // Pure presentation of backend-owned seconds, not a duration estimate.
    if (seconds < 60) return `${this._number(seconds)} s`;
    if (seconds < 3600) return `${this._number(seconds / 60, 1)} min`;
    return `${this._number(seconds / 3600, 1)} h`;
  }
  _protocolText(key, scheme) {
    return scheme === "https" ? this._t(key).replace("HTTP", "HTTPS") : this._t(key);
  }
  _history(stats, tcp = false, scheme = "http") {
    const protocolText = (key) => this._protocolText(key, tcp ? "tcp" : scheme);
    if (!stats?.periods) return `<div class="history"><div class="hint">${this._t("history_no_data")}</div></div>`;
    const rows = ["24h", "7d", "30d"].map((key) => {
      const row = stats.periods[key];
      if (!row) return "";
      const availability = Number.isFinite(row.availability) ? `${this._number(row.availability, 2)} %` : this._t("unknown");
      return `<tr><th scope="row" title="${this._date(row.start)}">${this._t(`period_${key}`)}</th><td>${availability}</td><td>${this._duration(row.observed_seconds)}</td><td>${this._number(row.outages)}</td><td>${this._duration(row.downtime_seconds)}</td></tr>`;
    }).join("");
    const points = Array.isArray(stats.latency) ? stats.latency.slice(0, 24) : [];
    const hasChart = points.some((point) => Number.isFinite(point.response_ms) || point.failed_checks > 0);
    const chart = hasChart ? `<h4 class="hint">${protocolText(tcp ? "stream_latency_history" : "latency_history")}</h4>
      <div class="history-chart" role="img" aria-label="${protocolText(tcp ? "stream_latency_history" : "latency_history")}">
      ${points.map((point) => {
        const measured = Number.isFinite(point.response_ms) && Number.isFinite(point.height_percent);
        const height = measured ? Math.min(100, Math.max(0, point.height_percent)) : 0;
        const failed = Number.isFinite(point.failed_checks) && point.failed_checks > 0;
        const label = `${this._date(point.time)} · ${measured ? this._number(point.response_ms, 1) + " ms" : this._t("not_checked")}${failed ? " · " + this._t("failed_checks") + ": " + this._number(point.failed_checks) : ""}`;
        return `<span class="history-bar${failed ? " failed" : ""}${measured ? "" : " missing"}" title="${label}">${measured ? `<i style="height:${height}%"></i>` : ""}</span>`;
      }).join("")}</div>
      <div class="history-scale sub"><span>${this._date(points[0]?.time)}</span><span>${this._date(points.at(-1)?.time)}</span></div>
      <div class="history-legend">${this._t("latency_max")}: ${Number.isFinite(stats.latency_max_ms) ? this._number(stats.latency_max_ms, 1) + " ms" : this._t("unknown")} · ${this._t("latency_red")}</div>` : `<div class="hint">${this._t("history_no_latency")}</div>`;
    return `<section class="history"><h4>${protocolText(tcp ? "stream_history" : "history")}</h4>
      <table class="history-table"><thead><tr><th scope="col">${this._t("history_period")}</th><th scope="col">${this._t("history_availability")}</th><th scope="col">${this._t("history_coverage")}</th><th scope="col">${this._t("history_outages")}</th><th scope="col">${this._t("history_downtime")}</th></tr></thead><tbody>${rows}</tbody></table>
      <div class="hint">${this._t("history_note")}</div>
      <div class="details">${this._detail("history_last_outage", stats.last_outage ? this._date(stats.last_outage) : this._t("unknown"))}
      ${this._detail("history_last_duration", this._duration(stats.last_outage_seconds))}</div>
      ${chart}</section>`;
  }
  _probeScheme(host) {
    return host.probe_scheme === "https" ? "https" : "http";
  }
  _certificateLabel(host) {
    return host.certificate_id === 0 ? this._t("no_certificate") : this._text(host.certificate_name || host.certificate_id);
  }
  _tlsError(item) {
    return ["tls_untrusted_ca", "tls_expired", "tls_not_yet_valid", "tls_hostname_mismatch", "tls_certificate_invalid", "tls_handshake_failed"].includes(item.tls_error) ? this._t(item.tls_error) : "";
  }
  _tlsDetail(host) {
    const error = this._tlsError(host);
    return error ? `<div class="failure">${error}</div>` : "";
  }
  _host(host, openHosts, probesEnabled = false) {
    const name = host.domain_names?.[0] ?? null;
    const aliases = Array.isArray(host.domain_names) ? host.domain_names.slice(1).map(escapeHtml).join(", ") : "";
    const target = host.forward_host === null || host.forward_host === undefined
      ? this._t("unknown")
      : this._text(host.forward_host);
    const pausedLabel = host.monitoring_mode === "maintenance" ? "host_maintenance"
      : host.monitoring_mode === "monitoring_disabled" ? "host_monitoring_disabled" : null;
    const pausedTag = pausedLabel ? `<span class="tag idle">${this._t(pausedLabel)}</span>` : null;
    const http = pausedTag ?? this._tag(host.http_reachable, "reachable", this._tlsError(host) ? "tls_failed" : "unreachable", "not_checked");
    const tcp = pausedTag ?? this._tag(host.tcp_reachable, "reachable", "unreachable", "not_checked");
    const code = host.http_status === null || host.http_status === undefined ? "" : ` · ${this._number(host.http_status)}`;
    const measuredTime = typeof host.response_ms === "number" && Number.isFinite(host.response_ms);
    const time = measuredTime ? `${this._number(host.response_ms, 1)} ms` : this._t("unknown");
    const certificate = this._certificateLabel(host);
    const id = String(host.id);
    const isOpen = openHosts.has(id);
    const compactStatus = host.monitoring_mode === "maintenance" && pausedTag ? pausedTag : (host.enabled === false
      ? this._settingTag(host.enabled)
      : pausedTag ?? `<span class="summary-http"><span class="label">${this._t(this._probeScheme(host))}</span>${http}${code ? `<span class="http-code">${code}</span>` : ""}</span>`);
    const latency = measuredTime ? time : "—";
    return `<details class="panel host-panel" data-host-id="${escapeHtml(id)}"${isOpen ? " open" : ""}>
      <summary class="host-summary">
        <span class="domain host-name">${this._text(name)}</span>
        <span class="host-metrics">${compactStatus}<span class="latency" title="${this._protocolText("proxy_response_time", this._probeScheme(host))}">${latency}</span></span>
        <span class="chevron" aria-hidden="true"></span>
      </summary>
      <div class="host-body">
        ${aliases ? `<div class="sub">${aliases}</div>` : ""}
        <div class="details">
          ${this._detail("target", `<span>${target}</span><div class="sub">${this._text(host.forward_scheme?.toUpperCase())} · ${this._text(host.forward_port)}</div>`)}
          ${this._detail("enabled", this._settingTag(host.enabled))}
          ${this._detail("configuration", this._tag(host.nginx_online, "config_on", "config_off"))}
          ${this._detail(this._probeScheme(host), http + code)}
          ${this._detail("tcp", tcp)}
          ${this._detail("proxy_response_time", time, this._probeScheme(host))}
          ${this._detail("certificate", certificate)}
          ${Number.isFinite(host.threshold_override_ms) ? this._detail("host_threshold", host.threshold_override_ms === 0 ? this._t("disabled") : this._number(host.threshold_override_ms) + " ms") : ""}
          ${Number.isFinite(host.failure_count_override) ? this._detail("host_failure_count", this._number(host.failure_count_override)) : ""}
        </div>
        ${this._tlsDetail(host)}
        ${["http_error_and_tcp_failure", "http_error", "http_connection_and_tcp_failure", "http_connection_failure"].includes(host.failure_kind) ? `<div class="failure">${this._t(host.failure_kind)}</div>` : ""}
        ${probesEnabled && (host.enabled === true || host.monitoring_mode === "maintenance") ? this._history(host.statistics, false, this._probeScheme(host)) : ""}
      </div>
    </details>`;
  }
  _redirection(host, openHosts, probesEnabled = false) {
    const id = `redirect-${host.id}`;
    const paused = host.maintenance === true;
    const badge = paused ? `<span class="tag idle">${this._t("host_maintenance")}</span>`
      : host.enabled === false ? this._settingTag(false)
      : this._tag(host.matches, "redirection_matches", this._tlsError(host) ? "tls_failed" : "redirection_mismatch", "not_checked");
    const code = Number.isFinite(host.http_status) ? ` · ${this._number(host.http_status)}` : "";
    const measuredTime = Number.isFinite(host.response_ms);
    const time = measuredTime ? this._number(host.response_ms, 1) + " ms" : this._t("unknown");
    const target = this._text(host.forward_domain_name);
    const aliases = Array.isArray(host.domain_names) ? host.domain_names.slice(1).map(escapeHtml).join(", ") : "";
    const compactStatus = paused || host.enabled === false ? badge : `<span class="summary-http"><span class="label">${this._t(this._probeScheme(host))}</span>${badge}${code ? `<span class="http-code">${code}</span>` : ""}</span>`;
    return `<details class="panel host-panel" data-host-id="${escapeHtml(id)}"${openHosts.has(id) ? " open" : ""}>
      <summary class="host-summary">
        <span class="domain host-name">${this._text(host.domain_names?.[0] ?? `#${host.id}`)}</span>
        <span class="host-metrics">${compactStatus}<span class="latency" title="${this._protocolText("redirection_response_time", this._probeScheme(host))}">${measuredTime ? time : "—"}</span></span>
        <span class="chevron" aria-hidden="true"></span>
      </summary>
      <div class="host-body">
        ${aliases ? `<div class="sub">${aliases}</div>` : ""}
        <div class="details redirection-details">
          ${this._detail("target", `<span>${target}</span><div class="sub">${this._t("redirection_forward_scheme")}: ${this._text(host.forward_scheme?.toUpperCase())}</div>`)}
          ${this._detail("forward_http_code", this._number(host.forward_http_code))}
          ${this._detail("enabled", this._settingTag(host.enabled))}
          ${this._detail("configuration", this._tag(host.nginx_online, "config_on", "config_off"))}
          ${this._detail(this._probeScheme(host), badge + code)}
          ${this._detail("redirection_response_time", time, this._probeScheme(host))}
          ${this._detail("preserve_path", this._tag(host.preserve_path, "config_on", "config_off"))}
          ${this._detail("certificate", this._certificateLabel(host))}
        </div>
        ${this._tlsDetail(host)}
        ${probesEnabled && (host.enabled === true || paused) ? this._history(host.statistics, false, this._probeScheme(host)) : ""}
      </div>
    </details>`;
  }
  _redirectionSummary(view) {
    const counts = view?.counts ?? {};
    const tiles = [
      this._tile("redirection_host_count", counts.redirection_host_count),
      this._tile("redirection_enabled_count", counts.redirection_enabled_count),
      this._tile("redirection_online_count", counts.redirection_online_count),
      this._tile("redirection_maintenance_count", counts.redirection_maintenance_count),
      ...(view?.probes_enabled ? [
        this._tile("redirection_match_count", counts.redirection_match_count, "good"),
        this._tile("redirection_failed_count", counts.redirection_failed_count, counts.redirection_failed_count > 0 ? "bad" : ""),
        this._tile("redirection_unverified_count", counts.redirection_unverified_count),
      ] : []),
    ].join("");
    return `<section class="section" data-section="redirection-summary"><h3>${this._t("redirection_summary")}</h3>
      <div class="grid">${tiles}</div>${!view?.probes_enabled ? `<div class="hint">${this._t("checks_disabled")}</div>` : ""}</section>`;
  }
  _redirectionHosts(view, openHosts, showSummary) {
    const hosts = Array.isArray(view?.hosts) ? view.hosts.map(host => this._redirection(host, openHosts, view.probes_enabled)).join("") : "";
    const hint = Array.isArray(view?.hosts) ? "no_redirections" : "redirections_unavailable";
    return `<section class="section" data-section="redirections"><h3>${this._t("redirection_hosts")}</h3>
      ${!showSummary && !view?.probes_enabled ? `<div class="hint">${this._t("checks_disabled")}</div>` : ""}${hosts || `<div class="empty">${this._t(hint)}</div>`}</section>`;
  }
  _stream(host, view, openHosts) {
    const id = `stream-${host.id}`;
    const paused = host.maintenance === true;
    const badge = paused ? `<span class="tag idle">${this._t("host_maintenance")}</span>`
      : host.enabled === false ? this._settingTag(false)
      : host.tcp_forwarding === false && host.udp_forwarding === true ? `<span class="tag idle">${this._t("stream_udp_unverified")}</span>`
      : this._tag(host.reachable, "reachable", "unreachable", "not_checked");
    const measured = Number.isFinite(host.response_ms);
    const time = measured ? this._number(host.response_ms, 1) + " ms" : this._t("unknown");
    const compact = paused || host.enabled === false || host.tcp_forwarding !== true ? badge :
      `<span class="summary-http"><span class="label">TCP</span>${badge}</span>`;
    return `<details class="panel host-panel" data-host-id="${escapeHtml(id)}"${openHosts.has(id) ? " open" : ""}>
      <summary class="host-summary">
        <span class="domain host-name">${this._t("stream_incoming_port")} ${this._text(host.incoming_port)}</span>
        <span class="host-metrics">${compact}${measured ? `<span class="latency" title="${this._t("stream_connection_time")}">${time}</span>` : ""}</span>
        <span class="chevron" aria-hidden="true"></span>
      </summary>
      <div class="host-body">
        <div class="details redirection-details">
          ${this._detail("target", `<span>${this._text(host.forwarding_host)}</span><div class="sub">${this._t("stream_forwarding_port")}: ${this._text(host.forwarding_port)}</div>`)}
          ${this._detail("stream_listener_host", this._text(view.listener_host))}
          ${this._detail("enabled", this._settingTag(host.enabled))}
          ${this._detail("configuration", this._tag(host.nginx_online, "config_on", "config_off"))}
          ${this._detail("tcp_forwarding", this._tag(host.tcp_forwarding, "config_on", "config_off"))}
          ${this._detail("udp_forwarding", this._tag(host.udp_forwarding, "config_on", "config_off"))}
          ${this._detail("stream_tcp_reachable", badge)}
          ${this._detail("stream_target_tcp_reachable", paused ? badge : this._tag(host.target_reachable, "reachable", "unreachable", "not_checked"))}
          ${this._detail("stream_connection_time", time)}
          ${this._detail("certificate", this._certificateLabel(host))}
        </div>
        ${view.probes_enabled && host.tcp_forwarding === true && (host.enabled === true || paused) ? this._history(host.statistics, true) : ""}
      </div>
    </details>`;
  }
  _streamSummary(view) {
    const counts = view?.counts ?? {};
    const tiles = [
      ...["stream_count", "stream_enabled_count", "stream_disabled_count", "stream_online_count", "stream_maintenance_count"].map(key => this._tile(key, counts[key])),
      ...(view?.probes_enabled ? [
        this._tile("stream_reachable_count", counts.stream_reachable_count, "good"),
        this._tile("stream_failed_count", counts.stream_failed_count, counts.stream_failed_count > 0 ? "bad" : ""),
        this._tile("stream_unverified_count", counts.stream_unverified_count),
      ] : []),
    ].join("");
    return `<section class="section" data-section="stream-summary"><h3>${this._t("stream_summary")}</h3>
      <div class="grid">${tiles}</div><div class="hint">${this._t(view?.probes_enabled ? "stream_probe_note" : "checks_disabled")}</div></section>`;
  }
  _streamHosts(view, openHosts, showSummary) {
    const rows = Array.isArray(view?.hosts) ? view.hosts.map(host => this._stream(host, view, openHosts)).join("") : "";
    const hint = Array.isArray(view?.hosts) ? "no_streams" : "streams_unavailable";
    return `<section class="section" data-section="streams"><h3>${this._t("streams")}</h3>
      ${!showSummary ? `<div class="hint">${this._t(view?.probes_enabled ? "stream_probe_note" : "checks_disabled")}</div>` : ""}${rows || `<div class="empty">${this._t(hint)}</div>`}</section>`;
  }
  _deadHost(host, view, openHosts) {
    const id = `dead-${host.id}`;
    const paused = host.maintenance === true;
    const badge = paused ? `<span class="tag idle">${this._t("host_maintenance")}</span>`
      : host.enabled === false ? this._settingTag(false)
      : this._tag(host.matches, "dead_host_matches", this._tlsError(host) ? "tls_failed" : "dead_host_mismatch", "not_checked");
    const code = Number.isFinite(host.http_status) ? ` · ${this._number(host.http_status)}` : "";
    const measured = Number.isFinite(host.response_ms);
    const time = measured ? this._number(host.response_ms, 1) + " ms" : this._t("unknown");
    const aliases = Array.isArray(host.domain_names) ? host.domain_names.slice(1).map(escapeHtml).join(", ") : "";
    const compact = paused || host.enabled === false ? badge : `<span class="summary-http"><span class="label">${this._t(this._probeScheme(host))}</span>${badge}${code ? `<span class="http-code">${code}</span>` : ""}</span>`;
    return `<details class="panel host-panel" data-host-id="${escapeHtml(id)}"${openHosts.has(id) ? " open" : ""}>
      <summary class="host-summary">
        <span class="domain host-name">${this._text(host.domain_names?.[0] ?? `#${host.id}`)}</span>
        <span class="host-metrics">${compact}${measured ? `<span class="latency" title="${this._protocolText("dead_host_response_time", this._probeScheme(host))}">${time}</span>` : ""}</span>
        <span class="chevron" aria-hidden="true"></span>
      </summary>
      <div class="host-body">
        ${aliases ? `<div class="sub">${aliases}</div>` : ""}
        <div class="details redirection-details">
          ${this._detail("forward_http_code", this._number(host.expected_status))}
          ${this._detail("enabled", this._settingTag(host.enabled))}
          ${this._detail("configuration", this._tag(host.nginx_online, "config_on", "config_off"))}
          ${this._detail(this._probeScheme(host), badge + code)}
          ${this._detail("dead_host_response_time", time, this._probeScheme(host))}
          ${this._detail("dead_host_ssl_forced", this._tag(host.ssl_forced, "config_on", "config_off"))}
          ${this._detail("certificate", this._certificateLabel(host))}
        </div>
        ${this._tlsDetail(host)}
        ${view.probes_enabled && (host.enabled === true || paused) ? this._history(host.statistics, false, this._probeScheme(host)) : ""}
      </div>
    </details>`;
  }
  _deadHostSummary(view) {
    const counts = view?.counts ?? {};
    const tiles = [
      ...["dead_host_count", "dead_host_enabled_count", "dead_host_disabled_count", "dead_host_online_count", "dead_host_maintenance_count"].map(key => this._tile(key, counts[key])),
      ...(view?.probes_enabled ? [
        this._tile("dead_host_match_count", counts.dead_host_match_count, "good"),
        this._tile("dead_host_failed_count", counts.dead_host_failed_count, counts.dead_host_failed_count > 0 ? "bad" : ""),
        this._tile("dead_host_unverified_count", counts.dead_host_unverified_count),
      ] : []),
    ].join("");
    return `<section class="section" data-section="dead-host-summary"><h3>${this._t("dead_host_summary")}</h3>
      <div class="grid">${tiles}</div><div class="hint">${this._t(view?.probes_enabled ? "dead_host_probe_note" : "checks_disabled")}</div></section>`;
  }
  _deadHosts(view, openHosts, showSummary) {
    const rows = Array.isArray(view?.hosts) ? view.hosts.map(host => this._deadHost(host, view, openHosts)).join("") : "";
    const hint = Array.isArray(view?.hosts) ? "no_dead_hosts" : "dead_hosts_unavailable";
    return `<section class="section" data-section="dead-hosts"><h3>${this._t("dead_hosts")}</h3>
      ${!showSummary ? `<div class="hint">${this._t(view?.probes_enabled ? "dead_host_probe_note" : "checks_disabled")}</div>` : ""}${rows || `<div class="empty">${this._t(hint)}</div>`}</section>`;
  }
  _certificate(cert, instance) {
    const names = Array.isArray(cert.domain_names) ? cert.domain_names.map(escapeHtml).join(", ") : "";
    const action = cert.renewal;
    const showRenew = this._hass?.user?.is_admin === true && typeof instance === "string" &&
      typeof action?.confirmation_token === "string" && Number.isSafeInteger(cert.id) && cert.id > 0;
    const pending = this._renewalPending.has(instance);
    const failed = this._renewalError?.instance === instance && this._renewalError?.token === action?.confirmation_token;
    const status = this._renewalPending.get(instance) === cert.id ? "running" : action?.status;
    const labels = {running:"renewal_running", renewed:"renewal_renewed", unconfirmed:"renewal_unconfirmed", failed:"renewal_failed", denied:"renewal_denied"};
    const localFailure = failed && !["running", "failed", "denied", "unconfirmed"].includes(status);
    const statusText = localFailure ? this._t("renewal_unconfirmed") : labels[status] ? this._t(labels[status]) : "";
    const tone = status === "renewed" && !localFailure ? "good" : status === "running" ? "idle" : "warning";
    const controls = showRenew ? `<div class="certificate-actions">
      <button type="button" class="certificate-renew" data-renew-certificate="${cert.id}"${action.busy || pending ? " disabled" : ""}>${this._t("renew_certificate")}</button>
      ${statusText ? `<span class="renewal-status ${tone}" role="status">${statusText}</span>` : ""}
      </div>${action.experimental ? `<div class="hint warning">${this._t("renewal_plus_warning")}</div>` : ""}` : "";
    return `<article class="panel"><div class="domain">${this._text(cert.name || cert.domain_names?.[0])}</div>
      ${names ? `<div class="sub">${names}</div>` : ""}
      <div class="details">${this._detail("provider", this._text(cert.provider))}
        ${this._detail("expires_on", this._date(cert.expires_on))}</div>${controls}</article>`;
  }
  async _renewCertificate(id) {
    const entity = this._hass?.states?.[this._renderedEntity];
    const attributes = entity?.attributes;
    const instance = attributes?.nginx_proxy_insight_instance;
    const cert = attributes?.overview?.certificates?.find(item => item.id === id);
    const action = cert?.renewal;
    if (this._hass?.user?.is_admin !== true || entity?.state !== "ready" ||
        attributes?.nginx_proxy_insight_dashboard !== true || !instance ||
        typeof action?.confirmation_token !== "string" || action.busy ||
        this._renewalPending.has(instance)) return;
    const name = cert.name || cert.domain_names?.[0] || String(id);
    const message = localize(this._hass, "renewal_confirm") + "\n\n" +
      String(attributes.instance_name || instance) + "\n" + name +
      (action.experimental ? "\n\n" + localize(this._hass, "renewal_plus_warning") : "");
    if (!window.confirm(message)) return;
    this._renewalPending.set(instance, id);
    this._renewalError = null;
    this._previousEntity = null;
    this._signature = null;
    this._render();
    try {
      await this._hass.callService("nginx_proxy_insight", "renew_certificate", {
        entry_id: instance, certificate_id: id,
        confirmation_token: action.confirmation_token, confirm: true,
        acknowledge_revocation: action.experimental === true,
      });
    } catch {
      // The server might already have accepted the request. Do not retry.
      this._renewalError = {instance, token: action.confirmation_token};
    } finally {
      this._renewalPending.delete(instance);
      this._previousEntity = null;
      this._signature = null;
      this._render();
    }
  }
  _incident(item) {
    const name = item.kind === "api" ? this._t("api_status") : (item.name ? this._text(item.name) : "#" + this._text(item.host_id));
    const label = this._tlsError(item) || this._t(item.kind === "slow" && item.resource_type === "stream" ? "incident_slow_stream" : `incident_${item.kind}`);
    const tone = item.outcome || !item.confirmed ? "idle" : ["http", "api", "redirection", "listener_tcp", "dead_host"].includes(item.kind) ? "bad" : "warning";
    const status = item.outcome ? this._t(`incident_${item.outcome}`) : item.confirmed ? this._t("incident_active") : this._t("incident_unconfirmed");
    const measured = ["http", "redirection", "dead_host"].includes(item.kind) && Number.isFinite(item.http_status) ? " · " + this._number(item.http_status)
      : item.kind === "slow" && Number.isFinite(item.response_ms) ? " · " + this._number(item.response_ms, 1) + " ms" : "";
    return `<div class="health-incident"><div class="domain">${name}</div>
      <div class="${tone}">${label}${measured} · ${status}</div>
      <div class="sub">${this._t("incident_since")}: ${this._date(item.started)}${item.ended ? " · " + this._date(item.ended) : ""}</div>
      <div class="sub">${this._t("incident_duration")}: ${this._duration(item.seconds)}</div></div>`;
  }
  _health(view, isOpen, showHealth, showIncidents) {
    if (!showHealth && !showIncidents) return "";
    const title = this._t(showHealth ? "health_title" : "incidents_title");
    if (!view) return `<section class="section panel"><h3>${title}</h3><div class="hint" role="status">${this._t("health_data_unavailable")}</div></section>`;
    const tone = {healthy:"good", warning:"warning", problem:"bad", inventory_unavailable:"bad"}[view.state] ?? "idle";
    const counts = view.counts ?? {};
    const labels = {healthy:"good", warning:"warning", problem:"bad", unverified:"idle", disabled:"idle"};
    for (const key of ["monitoring_disabled", "maintenance"]) {
      if (counts[key] > 0) labels[key] = "idle";
    }
    const active = showIncidents && Array.isArray(view.active) ? view.active.map((item) => this._incident(item)).join("") : "";
    const recent = showIncidents && Array.isArray(view.recent) ? view.recent.map((item) => this._incident(item)).join("") : "";
    return `<section class="section panel" data-section="health"><div class="health-head"><h3>${title}</h3>
      ${showHealth ? `<span class="tag ${tone}">${this._t(`health_${view.state}`)}</span>` : ""}</div>
      ${showHealth ? `<div class="health-counts">${Object.entries(labels).map(([key, color]) => `<span class="${color}"><strong>${this._number(counts[key])}</strong> ${this._t(`health_count_${key}`)}</span>`).join("")}</div>
      ${view.state !== "inventory_unavailable" && view.unavailable_groups?.length ? `<div class="hint">${this._t("health_partial_inventory")}</div>` : ""}
      <div class="hint">${this._t("health_threshold")}: ${view.threshold_ms === 0 ? this._t("disabled") : this._number(view.threshold_ms) + " ms"}${view.failure_count > 1 ? ` · ${this._number(view.failure_count)} ${this._t("health_failure_count")}` : ""}</div>` : ""}
      ${showIncidents ? `${active || `<div class="hint">${this._t("health_no_incidents")}</div>`}
      ${recent ? `<details class="health-recent"${isOpen ? " open" : ""}><summary>${this._t("health_recent")}</summary>${recent}</details>` : ""}
      ${active || recent ? `<div class="hint">${this._t("health_duration_note")}</div>` : ""}` : ""}</section>`;
  }
  _render() {
    if (!this._hass) return;
    const [showHeader, showSummary, showHealth, showIncidents, showHosts, showCertificates, showRedirectionSummary, showRedirectionHosts, showStreamSummary, showStreams, showDeadHostSummary, showDeadHosts] = SECTIONS.map((key) => isShown(this._config, key));
    const all = this._config.entity ? [] : candidates(this._hass);
    const entity = this._config.entity ? this._hass.states?.[this._config.entity] : (all.length === 1 ? all[0] : null);
    const attributes = entity?.attributes;
    const view = attributes?.overview;
    const instance = attributes?.nginx_proxy_insight_instance;
    const healthEntity = instance && (showHealth || showIncidents) ? Object.values(this._hass.states ?? {}).find(
      (state) => state.attributes?.nginx_proxy_insight_health === instance
    ) : null;
    const health = healthEntity?.attributes?.health;
    const metadata = JSON.stringify([this._config, language(this._hass), locale(this._hass),
      this._hass.config?.time_zone, this._hass.user?.is_admin === true, all.map((item) => item.entity_id)]);
    if (entity === this._previousEntity && healthEntity === this._previousHealth && metadata === this._previousMetadata) return;
    this._previousHealth = healthEntity;
    this._previousEntity = entity;
    this._previousMetadata = metadata;
    // Ignore changes to hidden sections: independent cards should not rebuild
    // their markup when unrelated latency samples or incident history change.
    const signature = JSON.stringify([metadata, entity?.entity_id, entity?.state,
      attributes?.nginx_proxy_insight_dashboard, Boolean(view), view?.schema_version,
      showHeader ? [attributes?.instance_name, view?.api_status, view?.version] : null,
      showSummary ? [view?.counts, view?.probes_enabled] : null,
      showHosts ? [view?.hosts, view?.probes_enabled] : null,
      showCertificates ? [view?.certificates, view?.certificates_enabled, view?.certificate_timezone_required] : null,
      showRedirectionSummary ? [view?.redirections?.counts, view?.redirections?.probes_enabled] : null,
      showRedirectionHosts ? [view?.redirections?.hosts, view?.redirections?.probes_enabled] : null,
      showStreamSummary ? [view?.streams?.counts, view?.streams?.probes_enabled] : null,
      showStreams ? [view?.streams?.hosts, view?.streams?.probes_enabled, view?.streams?.listener_host] : null,
      showDeadHostSummary ? [view?.dead_hosts?.counts, view?.dead_hosts?.probes_enabled] : null,
      showDeadHosts ? [view?.dead_hosts?.hosts, view?.dead_hosts?.probes_enabled] : null,
      health?.state,
      showHealth ? [health?.counts, health?.threshold_ms, health?.failure_count] : null,
      showIncidents ? [health?.active, health?.recent] : null]);
    if (signature === this._signature) return;
    this._signature = signature;
    // Capture the browser's native disclosure state before replacing any markup.
    // Key by instance as NPM resource IDs can overlap across instances.
    this._rememberOpenHosts();
    const recent = this._content.querySelector?.("details.health-recent");
    if (recent && this._renderedEntity) this._openHealth.set(this._renderedEntity, recent.open);
    const focused = this.shadowRoot.activeElement;
    const focusedId = focused?.matches("summary.host-summary")
      ? focused.parentElement.dataset.hostId : null;
    const restoreFocus = this._renderedEntity === entity?.entity_id;
    this._renderedEntity = entity?.entity_id ?? null;
    const openHosts = this._openHosts.get(this._renderedEntity) ?? new Set();
    const title = this._config.title?.trim() ? escapeHtml(this._config.title) : this._t("title");
    const header = (extra = "") => showHeader ? `<div class="heading"><div><h2>${title}</h2>
      ${attributes?.instance_name ? `<div class="sub">${escapeHtml(attributes.instance_name)}</div>` : ""}</div>${extra}</div>` : "";
    if (!SECTIONS.some((key) => isShown(this._config, key))) {
      this._content.innerHTML = `<div class="empty" role="status">${this._t("no_sections")}</div>`;
      return;
    }
    let error = null;
    if (!entity || (this._config.entity && attributes?.nginx_proxy_insight_dashboard !== true)) {
      error = this._config.entity ? "missing_instance" : all.length > 1 ? "multiple_instances" : "no_instance";
    } else if (entity.state === "unavailable" || entity.state === "unknown" || !view) {
      error = entity.state === "unavailable" ? "inventory_unavailable" : "unavailable";
    } else if (view.schema_version !== 1) {
      error = "unsupported_schema";
    }
    const matchingHealth = health && (error === "inventory_unavailable") === (health.state === "inventory_unavailable");
    const healthPanel = () => this._health(matchingHealth ? health : null, this._openHealth.get(this._renderedEntity), showHealth, showIncidents);
    if (error) {
      this._content.innerHTML = header() + `<div class="empty" role="status">${this._t(error)}</div>` + (error === "inventory_unavailable" && matchingHealth ? healthPanel() : "");
      return;
    }
    const counts = view.counts ?? {};
    const api = `<div class="api"><small>${this._t("api_status")}</small>${this._tag(view.api_status === "ok" ? true : view.api_status === "other" ? false : null, "api_ok", "other")}<small>${this._t("version")}: ${this._text(view.version)}</small></div>`;
    const tiles = showSummary ? [
      this._tile("proxy_host_count", counts.proxy_host_count),
      this._tile("enabled_host_count", counts.enabled_host_count),
      this._tile("disabled_host_count", counts.disabled_host_count),
      this._tile("nginx_online_count", counts.nginx_online_count),
      this._tile("proxy_reachable_count", counts.proxy_reachable_count, "good"),
      this._tile("proxy_unreachable_count", counts.proxy_unreachable_count, counts.proxy_unreachable_count > 0 ? "bad" : ""),
      this._tile("proxy_unverified_count", counts.proxy_unverified_count),
      this._tile("certificate_count", counts.certificate_count),
    ].join("") : "";
    const hosts = showHosts && Array.isArray(view.hosts) ? view.hosts.map((host) => this._host(host, openHosts, view.probes_enabled)).join("") : "";
    const certificates = showCertificates && Array.isArray(view.certificates) ? view.certificates.map((cert) => this._certificate(cert, instance)).join("") : "";
    const certHint = !view.certificates_enabled ? "cert_monitoring_disabled" : view.certificates === null ? "cert_unavailable" : "no_certificates";
    this._content.innerHTML = header(api) + `
      ${showSummary ? `<section class="section" data-section="summary"><h3>${this._t("proxy_summary")}</h3>
      <div class="grid">${tiles}</div><div class="hint">${this._t(view.probes_enabled ? "read_only" : "checks_disabled")}</div></section>` : ""}
      ${healthPanel()}
      ${showHosts ? `<section class="section" data-section="hosts"><h3>${this._t("proxy_hosts")}</h3>${!showSummary && !view.probes_enabled ? `<div class="hint">${this._t("checks_disabled")}</div>` : ""}${hosts || `<div class="empty">${this._t("no_hosts")}</div>`}</section>` : ""}
      ${showRedirectionSummary ? this._redirectionSummary(view.redirections) : ""}
      ${showRedirectionHosts ? this._redirectionHosts(view.redirections, openHosts, showRedirectionSummary) : ""}
      ${showStreamSummary ? this._streamSummary(view.streams) : ""}
      ${showStreams ? this._streamHosts(view.streams, openHosts, showStreamSummary) : ""}
      ${showDeadHostSummary ? this._deadHostSummary(view.dead_hosts) : ""}
      ${showDeadHosts ? this._deadHosts(view.dead_hosts, openHosts, showDeadHostSummary) : ""}
      ${showCertificates ? `<section class="section" data-section="certificates"><h3>${this._t("certificates")}</h3>${view.certificate_timezone_required === true ? `<div class="hint warning">${this._t("certificate_timezone_required")}</div>` : ""}${certificates || `<div class="empty">${this._t(certHint)}</div>`}</section>` : ""}`;
    if (restoreFocus && focusedId !== null) {
      const row = [...this._content.querySelectorAll("details[data-host-id]")]
        .find((item) => item.dataset.hostId === focusedId);
      row?.querySelector("summary")?.focus({ preventScroll: true });
    }
  }
}

class NginxProxyInsightCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
  }
  setConfig(config) { this._config = { ...config }; this._render(); }
  set hass(hass) { this._hass = hass; this._render(); }
  _t(key) { return escapeHtml(localize(this._hass, key)); }
  _change(key, value) {
    const config = { ...this._config };
    if (value === "") delete config[key]; else config[key] = value;
    this._config = config;
    this.dispatchEvent(new CustomEvent("config-changed", {
      detail: { config }, bubbles: true, composed: true,
    }));
  }
  _render() {
    const all = candidates(this._hass);
    const signature = JSON.stringify([this._config, language(this._hass), all.map((item) => [item.entity_id, item.attributes.instance_name])]);
    if (signature === this._signature) return;
    this._signature = signature;
    const selected = this._config.entity ?? "";
    const options = all.map((item) => `<option value="${escapeHtml(item.entity_id)}"${selected === item.entity_id ? " selected" : ""}>${escapeHtml(item.attributes.instance_name || item.entity_id)}</option>`).join("");
    const missing = selected && !all.some((item) => item.entity_id === selected) ? `<option value="${escapeHtml(selected)}" selected>${escapeHtml(selected)}</option>` : "";
    this.shadowRoot.innerHTML = `<style>:host{display:block;color:var(--primary-text-color);font:inherit} label{display:block;margin:10px 0} label span{display:block;margin-bottom:5px;font-size:13px} select,input[type=text]{box-sizing:border-box;width:100%;padding:10px;border:1px solid var(--divider-color);border-radius:8px;font:inherit;color:var(--primary-text-color);background:var(--card-background-color)} input[type=checkbox]{margin-right:8px;accent-color:var(--primary-color)} fieldset{margin:12px 0 0;padding:4px 10px;border:1px solid var(--divider-color);border-radius:8px} legend{font-size:13px;font-weight:600;color:var(--secondary-text-color);padding:0 4px}</style>
      <label><span>${this._t("instance")}</span><select id="entity"><option value="">${this._t("automatic")}</option>${options}${missing}</select></label>
      <label><span>${this._t("title_label")}</span><input id="title" type="text" value="${escapeHtml(this._config.title ?? "")}"></label>
      <label><span>${this._t("appearance")}</span><select id="appearance">
        <option value="home_assistant"${this._config.appearance !== "insight" ? " selected" : ""}>${this._t("appearance_home_assistant")}</option>
        <option value="insight"${this._config.appearance === "insight" ? " selected" : ""}>${this._t("appearance_insight")}</option>
      </select></label>
      <fieldset><legend>${this._t("visible_sections")}</legend>
      ${SECTIONS.map((key) => `<label><input id="${key}" type="checkbox" ${isShown(this._config, key) ? "checked" : ""}>${this._t(key)}</label>`).join("")}</fieldset>`;
    for (const id of ["entity", "title", "appearance", ...SECTIONS]) {
      const field = this.shadowRoot.getElementById(id);
      field.addEventListener("change", () => this._change(id, field.type === "checkbox" ? field.checked : field.value));
    }
  }
}

if (!customElements.get(TAG)) customElements.define(TAG, NginxProxyInsightCard);
if (!customElements.get(EDITOR)) customElements.define(EDITOR, NginxProxyInsightCardEditor);
window.customCards = window.customCards || [];
if (!window.customCards.some((card) => card.type === TAG)) {
  window.customCards.push({ type: TAG, name: "Nginx Proxy Insight", description: localize({language: navigator.language}, "description"), preview: true });
}
