/* Read-only NPM overview. All monitoring data, counts and flags come from HA. */
import { language, locale, localize } from "./localize.js";

const TAG = "nginx-proxy-insight-card";
const EDITOR = TAG + "-editor";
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
    --npi-ok: #5be3a5; --npi-error: #ff8a87; --npi-idle: #b6c8d2;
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
  .detail { min-width: 0; }
  .value { display: block; font-size: var(--npi-body-size); font-weight: 550; margin-top: 4px; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
  .hint { margin: 10px 0 0; color: var(--npi-muted); font-size: var(--npi-small-size); line-height: 1.45; }
  .empty { color: var(--npi-muted); font-size: var(--npi-body-size); padding: 16px 0; }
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
    this._renderedEntity = null;
  }
  static getConfigElement() { return document.createElement(EDITOR); }
  static getStubConfig() { return { show_hosts: true, show_certificates: true }; }
  setConfig(config) {
    this._config = { ...config };
    this._card.classList.toggle("insight", config.appearance === "insight");
    this._render();
  }
  set hass(hass) { this._hass = hass; this._render(); }
  getCardSize() { return 5; }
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
  _detail(key, value) { return `<div class="detail"><div class="label">${this._t(key)}</div><span class="value">${value}</span></div>`; }
  _tile(key, count, tone = "") {
    return `<div class="tile" title="${this._t(key)}"><div class="label">${this._t(key + "_short")}</div><div class="number ${count === null || count === undefined ? "unknown" : tone}">${this._number(count)}</div></div>`;
  }
  _rememberOpenHosts() {
    if (!this._renderedEntity) return;
    const rows = [...this._content.querySelectorAll("details[data-host-id]")];
    if (rows.length) {
      this._openHosts.set(this._renderedEntity, new Set(
        rows.filter((row) => row.open).map((row) => row.dataset.hostId)
      ));
    }
  }
  _host(host, openHosts) {
    const name = host.domain_names?.[0] ?? null;
    const aliases = Array.isArray(host.domain_names) ? host.domain_names.slice(1).map(escapeHtml).join(", ") : "";
    const target = host.forward_host === null || host.forward_host === undefined
      ? this._t("unknown")
      : this._text(host.forward_host);
    const http = this._tag(host.http_reachable, "reachable", "unreachable", "not_checked");
    const tcp = this._tag(host.tcp_reachable, "reachable", "unreachable", "not_checked");
    const code = host.http_status === null || host.http_status === undefined ? "" : ` · ${this._number(host.http_status)}`;
    const measuredTime = typeof host.response_ms === "number" && Number.isFinite(host.response_ms);
    const time = measuredTime ? `${this._number(host.response_ms, 1)} ms` : this._t("unknown");
    const certificate = host.certificate_id === 0 ? this._t("no_certificate") : this._text(host.certificate_id);
    const id = String(host.id);
    const isOpen = openHosts.has(id);
    const compactStatus = host.enabled === false
      ? this._settingTag(host.enabled)
      : `<span class="summary-http"><span class="label">${this._t("http")}</span>${http}${code ? `<span class="http-code">${code}</span>` : ""}</span>`;
    const latency = measuredTime ? time : "—";
    return `<details class="panel host-panel" data-host-id="${escapeHtml(id)}"${isOpen ? " open" : ""}>
      <summary class="host-summary">
        <span class="domain host-name">${this._text(name)}</span>
        <span class="host-metrics">${compactStatus}<span class="latency" title="${this._t("proxy_response_time")}">${latency}</span></span>
        <span class="chevron" aria-hidden="true"></span>
      </summary>
      <div class="host-body">
        ${aliases ? `<div class="sub">${aliases}</div>` : ""}
        <div class="details">
          ${this._detail("target", `<span>${target}</span><div class="sub">${this._text(host.forward_scheme?.toUpperCase())} · ${this._text(host.forward_port)}</div>`)}
          ${this._detail("enabled", this._settingTag(host.enabled))}
          ${this._detail("configuration", this._tag(host.nginx_online, "config_on", "config_off"))}
          ${this._detail("http", http + code)}
          ${this._detail("tcp", tcp)}
          ${this._detail("proxy_response_time", time)}
          ${this._detail("certificate", certificate)}
        </div>
      </div>
    </details>`;
  }
  _certificate(cert) {
    const names = Array.isArray(cert.domain_names) ? cert.domain_names.map(escapeHtml).join(", ") : "";
    return `<article class="panel"><div class="domain">${this._text(cert.name || cert.domain_names?.[0])}</div>
      ${names ? `<div class="sub">${names}</div>` : ""}
      <div class="details">${this._detail("provider", this._text(cert.provider))}
        ${this._detail("expires_on", this._date(cert.expires_on))}</div></article>`;
  }
  _render() {
    if (!this._hass) return;
    const all = this._config.entity ? [] : candidates(this._hass);
    const entity = this._config.entity ? this._hass.states?.[this._config.entity] : (all.length === 1 ? all[0] : null);
    const attributes = entity?.attributes;
    const view = attributes?.overview;
    const metadata = JSON.stringify([this._config, language(this._hass), locale(this._hass),
      this._hass.config?.time_zone, all.map((item) => item.entity_id)]);
    if (entity === this._previousEntity && metadata === this._previousMetadata) return;
    this._previousEntity = entity;
    this._previousMetadata = metadata;
    const signature = JSON.stringify([metadata, entity?.entity_id, entity?.state, attributes?.instance_name,
      attributes?.nginx_proxy_insight_dashboard, view]);
    if (signature === this._signature) return;
    this._signature = signature;
    // Capture the browser's native disclosure state before replacing any markup.
    // Key by instance as NPM resource IDs can overlap across instances.
    this._rememberOpenHosts();
    const focused = this.shadowRoot.activeElement;
    const focusedId = focused?.matches("summary.host-summary")
      ? focused.parentElement.dataset.hostId : null;
    const restoreFocus = this._renderedEntity === entity?.entity_id;
    this._renderedEntity = entity?.entity_id ?? null;
    const openHosts = this._openHosts.get(this._renderedEntity) ?? new Set();
    const title = this._config.title?.trim() ? escapeHtml(this._config.title) : this._t("title");
    const header = (extra = "") => `<div class="heading"><div><h2>${title}</h2>
      ${attributes?.instance_name ? `<div class="sub">${escapeHtml(attributes.instance_name)}</div>` : ""}</div>${extra}</div>`;
    let error = null;
    if (!entity || (this._config.entity && attributes?.nginx_proxy_insight_dashboard !== true)) {
      error = this._config.entity ? "missing_instance" : all.length > 1 ? "multiple_instances" : "no_instance";
    } else if (entity.state === "unavailable" || entity.state === "unknown" || !view) {
      error = "unavailable";
    } else if (view.schema_version !== 1) {
      error = "unsupported_schema";
    }
    if (error) {
      this._content.innerHTML = header() + `<div class="empty" role="status">${this._t(error)}</div>`;
      return;
    }
    const counts = view.counts ?? {};
    const api = `<div class="api"><small>${this._t("api_status")}</small>${this._tag(view.api_status === "ok" ? true : view.api_status === "other" ? false : null, "api_ok", "other")}<small>${this._t("version")}: ${this._text(view.version)}</small></div>`;
    const tiles = [
      this._tile("proxy_host_count", counts.proxy_host_count),
      this._tile("enabled_host_count", counts.enabled_host_count),
      this._tile("disabled_host_count", counts.disabled_host_count),
      this._tile("nginx_online_count", counts.nginx_online_count),
      this._tile("proxy_reachable_count", counts.proxy_reachable_count, "good"),
      this._tile("proxy_unreachable_count", counts.proxy_unreachable_count, counts.proxy_unreachable_count > 0 ? "bad" : ""),
      this._tile("proxy_unverified_count", counts.proxy_unverified_count),
      this._tile("certificate_count", counts.certificate_count),
    ].join("");
    const hosts = Array.isArray(view.hosts) ? view.hosts.map((host) => this._host(host, openHosts)).join("") : "";
    const certificates = Array.isArray(view.certificates) ? view.certificates.map((cert) => this._certificate(cert)).join("") : "";
    const certHint = !view.certificates_enabled ? "cert_monitoring_disabled" : view.certificates === null ? "cert_unavailable" : "no_certificates";
    this._content.innerHTML = header(api) + `<div class="grid">${tiles}</div>
      <div class="hint">${this._t(view.probes_enabled ? "read_only" : "checks_disabled")}</div>
      ${this._config.show_hosts !== false ? `<section class="section"><h3>${this._t("proxy_hosts")}</h3>${hosts || `<div class="empty">${this._t("no_hosts")}</div>`}</section>` : ""}
      ${this._config.show_certificates !== false ? `<section class="section"><h3>${this._t("certificates")}</h3>${certificates || `<div class="empty">${this._t(certHint)}</div>`}</section>` : ""}`;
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
    this.shadowRoot.innerHTML = `<style>:host{display:block;color:var(--primary-text-color);font:inherit} label{display:block;margin:10px 0} label span{display:block;margin-bottom:5px;font-size:13px} select,input[type=text]{box-sizing:border-box;width:100%;padding:10px;border:1px solid var(--divider-color);border-radius:8px;font:inherit;color:var(--primary-text-color);background:var(--card-background-color)} input[type=checkbox]{margin-right:8px;accent-color:var(--primary-color)}</style>
      <label><span>${this._t("instance")}</span><select id="entity"><option value="">${this._t("automatic")}</option>${options}${missing}</select></label>
      <label><span>${this._t("title_label")}</span><input id="title" type="text" value="${escapeHtml(this._config.title ?? "")}"></label>
      <label><span>${this._t("appearance")}</span><select id="appearance">
        <option value="home_assistant"${this._config.appearance !== "insight" ? " selected" : ""}>${this._t("appearance_home_assistant")}</option>
        <option value="insight"${this._config.appearance === "insight" ? " selected" : ""}>${this._t("appearance_insight")}</option>
      </select></label>
      <label><input id="show_hosts" type="checkbox" ${this._config.show_hosts !== false ? "checked" : ""}>${this._t("show_hosts")}</label>
      <label><input id="show_certificates" type="checkbox" ${this._config.show_certificates !== false ? "checked" : ""}>${this._t("show_certificates")}</label>`;
    for (const id of ["entity", "title", "appearance", "show_hosts", "show_certificates"]) {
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
