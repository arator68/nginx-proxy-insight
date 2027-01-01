/* Locale completeness and actual card behavior without an external JS test dependency. */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dictionaries, language, localize } from "../custom_components/nginx_proxy_insight/www/localize.js";

const expected = ["de", "en", "es", "fr", "it", "nl", "pl"];
assert.deepEqual(Object.keys(dictionaries).sort(), expected);
const keys = Object.keys(dictionaries.en).sort();
for (const lang of expected) {
  assert.deepEqual(Object.keys(dictionaries[lang]).sort(), keys);
  for (const key of keys) {
    const value = dictionaries[lang][key];
    assert.equal(typeof value, "string", lang + ":" + key);
    assert.ok(value.trim(), lang + ":" + key);
    const placeholders = (text) => Array.from(text.matchAll(/\{(\w+)\}/g), (match) => match[1]).sort();
    assert.deepEqual(placeholders(value), placeholders(dictionaries.en[key]));
  }
  assert.match(dictionaries[lang].renewal_plus_warning, /Nginx/);
  assert.equal(language({locale: {language: lang.toUpperCase()+"-XX"}}), lang);
  assert.equal(localize({language:lang}, "proxy_host_count"), dictionaries[lang].proxy_host_count);
}
assert.equal(language({locale:{language:"pt-BR"}}), "en");
assert.equal(language({locale:{language:"de-DE"},language:"en"}), "de");
const script = readFileSync(new URL("../custom_components/nginx_proxy_insight/www/nginx-proxy-insight-card.js", import.meta.url), "utf8");
for (const match of script.matchAll(/(?:_t|_tile|_detail)\("([a-z_]+)"/g)) {
  assert.ok(keys.includes(match[1]), "Untranslated card key: "+match[1]);
}
for (const match of script.matchAll(/_tile\("([a-z_]+)"/g)) {
  assert.ok(keys.includes(match[1] + "_short"), "Untranslated compact tile: " + match[1]);
}
// Only the opt-in look overrides the native ha-card surface.
const css = script.match(/const STYLES = `([\s\S]*?)`;/)[1];
const baseCardCss = css.match(/ha-card \{([\s\S]*?)\}/)[1];
assert.doesNotMatch(baseCardCss, /^\s*(background|border|border-radius|box-shadow)\s*:/m);
assert.match(css, /ha-card\.insight\s*\{[\s\S]*?background: linear-gradient/);
for (const token of ["primary-text-color", "secondary-text-color", "primary-color",
  "divider-color", "success-color", "error-color", "ha-border-radius-md",
  "ha-font-family-body", "ha-font-size-xl"]) {
  assert.ok(baseCardCss.includes("var(--" + token + ","), "Missing HA theme token: " + token);
}
const registry = new Map();
const contents = [];
// Model native <details> open state while keeping this test dependency-free.
class Content {
  constructor() { this._html = ""; this.rows = []; this.writes = 0; }
  set innerHTML(value) {
    this._html = value;
    this.writes += 1;
    this.rows = Array.from(value.matchAll(/<details class="panel host-panel" data-host-id="([^"]+)"( open)?>/g),
      (match) => ({ dataset: { hostId: match[1] }, open: Boolean(match[2]) }));
  }
  get innerHTML() { return this._html; }
  addEventListener(event, callback) { this[event] = callback; }
  querySelectorAll(selector) {
    assert.equal(selector, "details[data-host-id]");
    return this.rows;
  }
}
globalThis.HTMLElement = class {
  attachShadow() {
    const content = new Content();
    contents.push(content);
    const classes = new Set();
    const cardElement = {classList:{
      toggle(name, force) { if (force) classes.add(name); else classes.delete(name); },
      contains(name) { return classes.has(name); },
    }};
    const fields = new Map();
    this.shadowRoot = {innerHTML:"", querySelector:(selector)=>selector === "ha-card" ? cardElement : content,
      getElementById(id) {
        if (!fields.has(id)) fields.set(id, {addEventListener(event, callback) { this[event] = callback; }});
        return fields.get(id);
      },
    };
  }
  dispatchEvent(event) { this.lastEvent = event; }
};
globalThis.customElements = { get:(name)=>registry.get(name), define:(name, type)=>registry.set(name,type) };
globalThis.window = {};
await import("../custom_components/nginx_proxy_insight/www/nginx-proxy-insight-card.js");
const card = new (registry.get("nginx-proxy-insight-card"))();
const example = {
  entity_id:"sensor.test_dashboard",
  state:"ready",
  attributes:{
    nginx_proxy_insight_dashboard:true,
    instance_name:"Synthetic NPM",
    overview:{
      schema_version:1,api_status:"ok",version:"2.17.1",probes_enabled:true,certificates_enabled:true,
      counts:{proxy_host_count:1,enabled_host_count:1,disabled_host_count:0,nginx_online_count:1,
        proxy_reachable_count:0,proxy_unreachable_count:1,proxy_unverified_count:0,certificate_count:0},
      hosts:[{id:1,domain_names:["<img src=x onerror=alert(1)>"],enabled:true,nginx_online:true,
        forward_host:"upstream.example.test",forward_port:8080,forward_scheme:"http",certificate_id:0,
        http_reachable:false,http_status:502,response_ms:12.5,tcp_reachable:false}],
      certificates:[],
    },
  },
};
const hass = (lang, entities) => ({locale:{language:lang}, config:{time_zone:"Europe/Berlin"}, states:entities});
card.setConfig({});
assert.equal(card._card.classList.contains("insight"), false, "HA theme is the default");
card.hass = hass("de-DE", {[example.entity_id]:example});
const content = contents[0];
assert.ok(content.innerHTML.includes("Nicht erreichbar"));
assert.ok(content.innerHTML.includes("502"));
assert.ok(content.innerHTML.includes("12,5 ms"));
assert.ok(content.innerHTML.includes("&lt;img"));
assert.ok(!content.innerHTML.includes("<img"));
assert.ok(content.innerHTML.includes(dictionaries.de.proxy_host_count_short));
assert.ok(content.innerHTML.includes(dictionaries.de.proxy_unreachable_count_short));
assert.ok(content.innerHTML.includes(dictionaries.de.proxy_unreachable_count));
assert.equal(content.rows.length, 1);
assert.equal(content.rows[0].open, false, "host details start collapsed");
const previous = content.innerHTML;
const writes = content.writes;
content.rows[0].open = true;
card.hass = hass("de-DE", {[example.entity_id]:example,"sensor.unrelated":{state:"new",attributes:{}}});
assert.equal(content.innerHTML, previous);
assert.equal(content.writes, writes, "unrelated HA updates must not replace the card");
assert.equal(content.rows[0].open, true);
// Changes made by HA to the inherited theme do not rewrite monitoring markup.
card.hass = {...hass("de-DE", {[example.entity_id]:example}), themes:{darkMode:false}};
card.hass = {...hass("de-DE", {[example.entity_id]:example}), themes:{darkMode:true}};
assert.equal(content.writes, writes, "theme updates must not replace the card");
assert.equal(content.rows[0].open, true);
card.setConfig({appearance:"insight"});
assert.equal(card._card.classList.contains("insight"), true);
assert.equal(content.rows[0].open, true, "appearance switch keeps disclosure state");
card.setConfig({appearance:"home_assistant"});
assert.equal(card._card.classList.contains("insight"), false);
assert.equal(content.rows[0].open, true);
card.setConfig({appearance:"invalid"});
assert.equal(card._card.classList.contains("insight"), false, "unknown style falls back to HA theme");
card.setConfig({});
const updated = structuredClone(example);
updated.attributes.overview.hosts[0].response_ms = 24.7;
updated.attributes.overview.hosts.push({
  ...updated.attributes.overview.hosts[0], id:2, domain_names:["second.example.test"],
  enabled:false, http_reachable:null, http_status:null, response_ms:null,
});
card.hass = hass("de-DE", {[example.entity_id]:updated});
assert.ok(content.innerHTML.includes("24,7 ms"));
assert.deepEqual(content.rows.map((row) => row.open), [true, false],
  "keep the open row; a new host starts collapsed");
assert.match(content.innerHTML, /<summary class="host-summary">[\s\S]*?Deaktiviert[\s\S]*?<\/summary>/);
content.rows[0].open = false;
card.hass = hass("de-DE", {[example.entity_id]:example});
assert.deepEqual(content.rows.map((row) => row.open), [false], "explicit close survives refresh");
content.rows[0].open = true;
card.hass = hass("fr", {[example.entity_id]:example});
assert.ok(content.innerHTML.includes("Inaccessible"));
assert.equal(content.rows[0].open, true, "language switching keeps disclosure state");
const second = {...example,entity_id:"sensor.second_dashboard"};
card.hass = hass("de", {[example.entity_id]:example,[second.entity_id]:second});
assert.ok(content.innerHTML.includes(dictionaries.de.multiple_instances));
card.setConfig({entity:example.entity_id});
assert.ok(content.innerHTML.includes("502"));
assert.equal(content.rows[0].open, true);
card.setConfig({entity:second.entity_id});
assert.equal(content.rows[0].open, false, "identical IDs on another NPM instance are independent");
card.setConfig({entity:example.entity_id});
assert.equal(content.rows[0].open, true);
card.setConfig({entity:example.entity_id,show_hosts:false});
assert.equal(content.rows.length, 0);
card.setConfig({entity:example.entity_id});
assert.equal(content.rows[0].open, true, "temporarily hidden host list preserves user state");
card.hass = hass("en", {[example.entity_id]:{...example,state:"unavailable"}});
assert.ok(content.innerHTML.includes(dictionaries.en.inventory_unavailable));
assert.ok(!content.innerHTML.includes("502"));
card.hass = hass("en", {[example.entity_id]:example});
assert.equal(content.rows[0].open, true, "recovery restores disclosure state");
const large = structuredClone(example);
large.attributes.overview.hosts = Array.from({length:25}, (_,i) => ({
  ...example.attributes.overview.hosts[0], id:i+1, domain_names:["host-"+(i+1)+".example.test"],
}));
card.hass = hass("en", {[example.entity_id]:large});
assert.equal(content.rows.length, 25);
assert.equal(content.rows.filter((row)=>row.open).length, 1);
// The card renders backend-computed statistics, not fabricated data or a flat zero line.
const historical = structuredClone(example);
historical.attributes.overview.hosts[0].failure_kind = "http_error_and_tcp_failure";
const samplePeriod = {availability:75.5, observed_seconds:3600, outages:1, downtime_seconds:882, checks:4, start:"2026-01-02T03:00:00Z"};
historical.attributes.overview.hosts[0].statistics = {
  periods: {"24h":samplePeriod,"7d":{...samplePeriod,availability:null},"30d":{...samplePeriod,availability:null}},
  latency: [{time:"2026-01-02T03:00:00Z",response_ms:null,height_percent:null,failed_checks:null},
    {time:"2026-01-02T04:00:00Z",response_ms:42.5,height_percent:100,failed_checks:1}],
  latency_max_ms:42.5,last_outage:"2026-01-02T04:00:00Z",last_outage_seconds:882,
};
card.hass = hass("de-DE", {[example.entity_id]:historical});
assert.ok(content.innerHTML.includes("75,5 %"));
assert.ok(content.innerHTML.includes("14,7 min"));
assert.ok(content.innerHTML.includes("HTTP-Fehler und Ziel-TCP nicht erreichbar."));
assert.ok(content.innerHTML.includes("history-bar missing"));
assert.ok(content.innerHTML.includes("history-bar failed"));
assert.equal((content.innerHTML.match(/<i style="height:/g) || []).length, 1, "missing response times must not be plotted as zero");
assert.ok(content.innerHTML.includes("42,5 ms"));
assert.equal(content.rows[0].open, true);
card.setConfig({});
card.hass = hass("de-DE", {[example.entity_id]:{...historical,state:"unavailable",attributes:{nginx_proxy_insight_dashboard:true}}});
assert.ok(content.innerHTML.includes(dictionaries.de.inventory_unavailable));
assert.ok(!content.innerHTML.includes("75,5 %"));
card.hass = hass("de-DE", {[example.entity_id]:historical});
assert.equal(content.rows[0].open, true);

// Both appearance options are translated and selectable from the visual editor.
const editor = new (registry.get("nginx-proxy-insight-card-editor"))();
for (const lang of expected) {
  editor.hass = hass(lang, {[example.entity_id]:example});
  editor.setConfig({entity:example.entity_id});
  for (const key of ["appearance", "appearance_home_assistant", "appearance_insight"]) {
    assert.ok(editor.shadowRoot.innerHTML.includes(dictionaries[lang][key]),
      "Missing editor appearance label for " + lang + ":" + key);
  }
  assert.match(editor.shadowRoot.innerHTML, /<option value="home_assistant" selected>/);
  editor.setConfig({entity:example.entity_id,appearance:"insight"});
  assert.match(editor.shadowRoot.innerHTML, /<option value="insight" selected>/);
}
const styleField = editor.shadowRoot.getElementById("appearance");
styleField.value = "home_assistant";
styleField.change();
assert.equal(editor.lastEvent.type, "config-changed");
assert.deepEqual(editor.lastEvent.detail.config, {entity:example.entity_id, appearance:"home_assistant"});
console.log("Seven complete card dictionaries, appearance selection and rendering regression checks passed.");

// The health entity is associated by entry identity, not entity name or host ID,
// and can still describe API loss while the overview itself is unavailable.
const monitored = structuredClone(historical);
monitored.attributes.nginx_proxy_insight_instance = "entry-one";
const health = {
  entity_id:"sensor.renamed_health",
  state:"problem",
  attributes:{
    nginx_proxy_insight_health:"entry-one",
    health:{
      state:"problem", counts:{healthy:0, warning:0, problem:1, unverified:0, disabled:0},
      threshold_ms:1000,
      active:[{host_id:1, kind:"http", name:"<img src=x onerror=alert(1)>",
        started:"2026-01-02T03:00:00Z", last_seen:"2026-01-02T03:01:00Z",
        seconds:60, confirmed:true, ended:null, outcome:null, http_status:502}],
      recent:[],
    },
  },
};
const otherHealth = structuredClone(health);
otherHealth.entity_id = "sensor.other_health";
otherHealth.attributes.nginx_proxy_insight_health = "entry-two";
otherHealth.attributes.health.state = "healthy";
otherHealth.attributes.health.active = [];
card.hass = hass("de", {
  [monitored.entity_id]:monitored, [otherHealth.entity_id]:otherHealth, [health.entity_id]:health,
});
assert.ok(content.innerHTML.includes(dictionaries.de.health_title));
assert.ok(content.innerHTML.includes(dictionaries.de.incident_http));
assert.ok(content.innerHTML.includes(dictionaries.de.health_problem));
assert.ok(!content.innerHTML.includes("<img"));
const onlyHealthChanged = structuredClone(health);
onlyHealthChanged.attributes.health.active[0].seconds = 120;
card.hass = hass("de", {[monitored.entity_id]:monitored, [health.entity_id]:onlyHealthChanged});
assert.ok(content.innerHTML.includes("2 min"), "health updates render without an overview update");
// The central health card must render all types from the backend, not derive
// totals from the visible proxy-host list.
const combinedHealth = structuredClone(health);
combinedHealth.attributes.health.counts = {
  healthy:7, warning:0, problem:1, unverified:0, disabled:0,
};
combinedHealth.attributes.health.active = [{
  ...health.attributes.health.active[0], kind:"listener_tcp", resource_type:"stream",
  name:"TCP 19080", http_status:null,
}];
for (const lang of Object.keys(dictionaries)) {
  card.hass = hass(lang, {[monitored.entity_id]:monitored, [health.entity_id]:combinedHealth});
  assert.ok(content.innerHTML.includes(dictionaries[lang].incident_listener_tcp));
  assert.ok(content.innerHTML.includes("<strong>7</strong> " + dictionaries[lang].health_count_healthy));
  assert.ok(content.innerHTML.includes("<strong>1</strong> " + dictionaries[lang].health_count_problem));
}
combinedHealth.attributes.health.unavailable_groups = ["dead_host"];
card.hass = hass("de", {[monitored.entity_id]:monitored, [health.entity_id]:combinedHealth});
assert.ok(content.innerHTML.includes(dictionaries.de.health_partial_inventory));
const inventoryLost = {...monitored, state:"unavailable", attributes:{
  nginx_proxy_insight_dashboard:true, nginx_proxy_insight_instance:"entry-one",
}};
card.hass = hass("de", {[inventoryLost.entity_id]:inventoryLost, [health.entity_id]:health});
assert.ok(content.innerHTML.includes(dictionaries.de.inventory_unavailable));
assert.ok(!content.innerHTML.includes(dictionaries.de.incident_http), "do not render stale current health on inventory loss");
const apiFailure = structuredClone(health);
apiFailure.state = "inventory_unavailable";
apiFailure.attributes.health.state = "inventory_unavailable";
apiFailure.attributes.health.counts = {healthy:null, warning:null, problem:null, unverified:null, disabled:null};
apiFailure.attributes.health.active[0].confirmed = false;
apiFailure.attributes.health.active.push({
  ...apiFailure.attributes.health.active[0], kind:"api", host_id:null, name:null, confirmed:true, http_status:null,
});
card.hass = hass("de", {[inventoryLost.entity_id]:inventoryLost, [health.entity_id]:apiFailure});
assert.ok(content.innerHTML.includes(dictionaries.de.inventory_unavailable));
assert.ok(content.innerHTML.includes(dictionaries.de.incident_api));
assert.ok(content.innerHTML.includes(dictionaries.de.incident_unconfirmed));
assert.equal(content.rows.length, 0);
const resolved = structuredClone(health);
resolved.state = "healthy";
resolved.attributes.health.state = "healthy";
resolved.attributes.health.active = [];
resolved.attributes.health.recent = [{
  ...health.attributes.health.active[0], confirmed:false, outcome:"recovered", ended:"2026-01-02T03:02:00Z",
}];
card.hass = hass("de", {[monitored.entity_id]:monitored, [health.entity_id]:resolved});
assert.ok(content.innerHTML.includes(dictionaries.de.health_recent));
assert.ok(content.innerHTML.includes(dictionaries.de.incident_recovered));
for (const lang of expected) {
  for (const key of ["healthy", "warning", "problem", "unverified", "monitoring_disabled", "no_checks", "inventory_unavailable"]) {
    assert.ok(dictionaries[lang]["health_" + key]);
  }
  for (const key of ["http", "tcp", "slow", "api", "recovered", "monitoring_ended", "active", "unconfirmed"]) {
    assert.ok(dictionaries[lang]["incident_" + key]);
  }
}
console.log("Health rendering, API gaps, incident recovery and instance isolation passed.");

// Each block can be selected independently, including health without incidents
// and incidents without health counters. Missing options preserve the old card.
const sectionOptions = ["show_header", "show_summary", "show_health", "show_incidents", "show_hosts", "show_certificates", "show_redirection_summary", "show_redirection_hosts", "show_stream_summary", "show_streams", "show_dead_host_summary", "show_dead_hosts"];
const sectionConfig = (...enabled) => Object.fromEntries(sectionOptions.map((key) => [key, enabled.includes(key)]));
const bothHealth = structuredClone(health);
bothHealth.attributes.health.recent = resolved.attributes.health.recent;
const modularStates = {[monitored.entity_id]:monitored, [bothHealth.entity_id]:bothHealth};
card.hass = hass("de", modularStates);
card.setConfig({});
assert.equal(content.rows.length, 1);
assert.ok(content.innerHTML.includes(dictionaries.de.health_title));
assert.ok(content.innerHTML.includes(dictionaries.de.health_recent));
assert.deepEqual(registry.get("nginx-proxy-insight-card").getStubConfig(), sectionConfig(...sectionOptions.filter(key => !key.startsWith("show_redirection_") && !key.startsWith("show_stream") && !key.startsWith("show_dead_host"))));
for (let mask = 0; mask < (1 << sectionOptions.length); mask++) {
  const enabled = sectionOptions.filter((_,index) => mask & (1 << index));
  const config = sectionConfig(...enabled);
  card.setConfig(config);
  const html = content.innerHTML;
  assert.equal(html.includes('class="heading"'), config.show_header, "header " + mask);
  assert.equal(html.includes('data-section="summary"'), config.show_summary, "summary " + mask);
  assert.equal(html.includes(`<h3>${dictionaries.de.proxy_summary}</h3>`), config.show_summary, "proxy summary heading " + mask);
  assert.equal(html.includes('class="health-counts"'), config.show_health, "health " + mask);
  assert.equal(html.includes(dictionaries.de.incident_http), config.show_incidents, "incidents " + mask);
  assert.equal(html.includes(dictionaries.de.health_recent), config.show_incidents, "recent " + mask);
  assert.equal(html.includes('data-section="hosts"'), config.show_hosts, "hosts " + mask);
  assert.equal(html.includes('data-section="certificates"'), config.show_certificates, "certificates " + mask);
  assert.equal(html.includes('data-section="redirections"'), config.show_redirection_hosts, "redirections " + mask);
  assert.equal(html.includes('data-section="redirection-summary"'), config.show_redirection_summary, "redirection summary " + mask);
  assert.equal(html.includes('data-section="stream-summary"'), config.show_stream_summary, "stream summary " + mask);
  assert.equal(html.includes('data-section="streams"'), config.show_streams, "streams " + mask);
  assert.equal(html.includes('data-section="dead-host-summary"'), config.show_dead_host_summary, "404 summary " + mask);
  assert.equal(html.includes('data-section="dead-hosts"'), config.show_dead_hosts, "404 hosts " + mask);
  assert.equal(html.includes(dictionaries.de.no_sections), mask === 0, "empty configuration " + mask);
}
const healthCard = new (registry.get("nginx-proxy-insight-card"))();
const healthContent = contents.at(-1);
const hostsCard = new (registry.get("nginx-proxy-insight-card"))();
const hostsContent = contents.at(-1);
healthCard.setConfig(sectionConfig("show_health"));
hostsCard.setConfig(sectionConfig("show_hosts"));
healthCard.hass = hass("de", modularStates);
hostsCard.hass = hass("de", modularStates);
assert.equal(healthContent.rows.length, 0);
assert.ok(healthContent.innerHTML.includes(dictionaries.de.health_title));
assert.ok(!healthContent.innerHTML.includes(dictionaries.de.incident_http));
assert.equal(hostsContent.rows.length, 1);
assert.ok(!hostsContent.innerHTML.includes(dictionaries.de.health_title));
assert.ok(healthCard.getCardSize() < card.getCardSize());
hostsContent.rows[0].open = true;
const healthWrites = healthContent.writes;
const hostWrites = hostsContent.writes;
const changedHost = structuredClone(monitored);
changedHost.attributes.overview.hosts[0].response_ms = 31.7;
const changedStates = {...modularStates, [monitored.entity_id]:changedHost};
healthCard.hass = hass("de", changedStates);
hostsCard.hass = hass("de", changedStates);
assert.equal(healthContent.writes, healthWrites, "health-only card ignores hidden host updates");
assert.ok(hostsContent.writes > hostWrites);
assert.equal(hostsContent.rows[0].open, true);
const updatedHealth = structuredClone(bothHealth);
updatedHealth.attributes.health.active[0].seconds = 180;
const unchangedHealthWrites = healthContent.writes;
const unchangedHostWrites = hostsContent.writes;
const updatedStates = {...changedStates,[bothHealth.entity_id]:updatedHealth};
healthCard.hass = hass("de", updatedStates);
hostsCard.hass = hass("de", updatedStates);
assert.equal(healthContent.writes, unchangedHealthWrites, "hidden incidents do not re-render health counters");
assert.equal(hostsContent.writes, unchangedHostWrites, "host-only card ignores health changes");
healthCard.setConfig(sectionConfig("show_incidents"));
assert.ok(healthContent.innerHTML.includes(dictionaries.de.incidents_title));
assert.ok(healthContent.innerHTML.includes("3 min"));
assert.ok(!healthContent.innerHTML.includes('class="health-counts"'));
healthCard.hass = hass("de", {[inventoryLost.entity_id]:inventoryLost, [health.entity_id]:apiFailure});
assert.ok(healthContent.innerHTML.includes(dictionaries.de.inventory_unavailable));
assert.ok(healthContent.innerHTML.includes(dictionaries.de.incident_api));
hostsCard.hass = hass("de", {[inventoryLost.entity_id]:inventoryLost, [health.entity_id]:apiFailure});
assert.equal(hostsContent.rows.length, 0);
assert.ok(hostsContent.innerHTML.includes(dictionaries.de.inventory_unavailable));
assert.ok(!hostsContent.innerHTML.includes(dictionaries.de.incident_api));
healthCard.hass = hass("de", {[monitored.entity_id]:monitored});
assert.ok(healthContent.innerHTML.includes(dictionaries.de.health_data_unavailable));

for (const lang of expected) {
  editor.hass = hass(lang, modularStates);
  editor.setConfig(sectionConfig("show_health"));
  assert.ok(editor.shadowRoot.innerHTML.includes(dictionaries[lang].visible_sections));
  for (const key of sectionOptions) {
    assert.ok(editor.shadowRoot.innerHTML.includes(dictionaries[lang][key]));
    assert.match(editor.shadowRoot.innerHTML, new RegExp('id="' + key + '" type="checkbox" ' + (key === "show_health" ? "checked" : "") + ">"));
  }
}
editor.setConfig({});
const summaryToggle = editor.shadowRoot.getElementById("show_summary");
summaryToggle.type = "checkbox";
summaryToggle.checked = false;
summaryToggle.change();
assert.deepEqual(editor.lastEvent.detail.config, {show_summary:false});
assert.equal(editor.lastEvent.type, "config-changed");
console.log("All 4096 section combinations, independent card instances, hidden updates and localized editor toggles passed.");

// A paused host is explicitly identified without adding another panel or
// relying on a calculation in the card. Per-host overrides appear in details.
const maintenanceView = structuredClone(monitored);
const maintenanceHost = maintenanceView.attributes.overview.hosts[0];
Object.assign(maintenanceHost, {
  monitoring_mode:"maintenance", enabled:false, http_reachable:null, tcp_reachable:null,
  http_status:null, response_ms:null, failure_kind:null,
  threshold_override_ms:0, failure_count_override:3,
});
const maintenanceHealth = structuredClone(resolved);
maintenanceHealth.attributes.health.state = "no_checks";
maintenanceHealth.attributes.health.counts = {
  healthy:0,warning:0,problem:0,unverified:0,disabled:0,
  monitoring_disabled:0,maintenance:1,
};
maintenanceHealth.attributes.health.failure_count = 2;
const maintenanceStates = {
  [maintenanceView.entity_id]:maintenanceView,
  [maintenanceHealth.entity_id]:maintenanceHealth,
};
hostsCard.hass = hass("de", maintenanceStates);
assert.equal(hostsContent.rows.length, 1);
assert.ok(hostsContent.innerHTML.includes(dictionaries.de.host_maintenance));
assert.ok(hostsContent.innerHTML.includes(dictionaries.de.host_threshold));
assert.ok(hostsContent.innerHTML.includes(dictionaries.de.host_failure_count));
assert.ok(!hostsContent.innerHTML.includes(dictionaries.de.unreachable));
assert.ok(!hostsContent.innerHTML.includes('data-section="health"'));
healthCard.setConfig(sectionConfig("show_health"));
healthCard.hass = hass("de", maintenanceStates);
assert.ok(healthContent.innerHTML.includes(dictionaries.de.health_count_maintenance));
assert.ok(healthContent.innerHTML.includes(dictionaries.de.health_failure_count));
const stoppedView = structuredClone(maintenanceView);
stoppedView.attributes.overview.hosts[0].monitoring_mode = "monitoring_disabled";
stoppedView.attributes.overview.hosts[0].enabled = true;
hostsCard.hass = hass("de", {...maintenanceStates, [stoppedView.entity_id]:stoppedView});
assert.ok(hostsContent.innerHTML.includes(dictionaries.de.host_monitoring_disabled));
assert.ok(!hostsContent.innerHTML.includes(dictionaries.de.host_maintenance));
console.log("Maintenance, local monitoring exclusion and inherited defaults render correctly.");

// Redirection data and disclosure state stay separate, including equal resource IDs.
const redirectExample = structuredClone(example);
redirectExample.attributes.overview.redirections = {
  counts:{redirection_host_count:1,redirection_enabled_count:1,redirection_online_count:1,redirection_match_count:1,redirection_failed_count:0,redirection_unverified_count:0}, probes_enabled:true,
  hosts:[{id:1,domain_names:["redirect.test"],forward_domain_name:"<img target>",forward_scheme:"https",forward_http_code:301,preserve_path:true,enabled:true,nginx_online:true,certificate_id:0,matches:true,http_status:301,response_ms:8.2}],
};
card.setConfig({});
card.hass = hass("de", {[example.entity_id]:redirectExample});
assert.ok(!content.innerHTML.includes('data-section="redirections"'));
const onlyProxyWrites = content.writes;
const nextRedirect = structuredClone(redirectExample);
nextRedirect.attributes.overview.redirections.hosts[0].response_ms = 9.2;
card.hass = hass("de", {[example.entity_id]:nextRedirect});
assert.equal(content.writes, onlyProxyWrites);
card.setConfig(sectionConfig("show_hosts", "show_redirection_summary", "show_redirection_hosts"));
assert.ok(content.innerHTML.includes(dictionaries.de.redirection_matches));
assert.ok(content.innerHTML.includes("&lt;img target&gt;"));
assert.ok(!content.innerHTML.includes("<img target>"));
assert.deepEqual(content.rows.map(row => row.dataset.hostId), ["1", "redirect-1"]);
content.rows[1].open = true;
card.setConfig(sectionConfig("show_hosts"));
card.setConfig(sectionConfig("show_redirection_hosts"));
assert.equal(content.rows[0].open, true);
assert.ok(!content.innerHTML.includes('data-section="hosts"'));
const lostRedirect = structuredClone(nextRedirect);
lostRedirect.attributes.overview.redirections.hosts = null;
card.hass = hass("de", {[example.entity_id]:lostRedirect});
assert.ok(content.innerHTML.includes(dictionaries.de.redirections_unavailable));
// Both dev.13 sections stay visible with the legacy flag, and explicit
// new settings override only their respective section.
card.hass = hass("de", {[example.entity_id]:redirectExample});
card.setConfig({show_redirections:true});
assert.ok(content.innerHTML.includes('data-section="redirections"'));
assert.ok(content.innerHTML.includes('data-section="redirection-summary"'));
card.setConfig({show_redirections:true,show_redirection_hosts:false});
assert.ok(!content.innerHTML.includes('data-section="redirections"'));
assert.ok(content.innerHTML.includes('data-section="redirection-summary"'));
card.setConfig({show_redirections:true,show_redirection_summary:false});
assert.ok(content.innerHTML.includes('data-section="redirections"'));
assert.ok(!content.innerHTML.includes('data-section="redirection-summary"'));
// Separate cards only consume their own backend fields (no cross-render).
const redirectSummaryCard = new (registry.get("nginx-proxy-insight-card"))();
const redirectSummaryContent = contents.at(-1);
const redirectListCard = new (registry.get("nginx-proxy-insight-card"))();
const redirectListContent = contents.at(-1);
redirectSummaryCard.setConfig(sectionConfig("show_redirection_summary"));
redirectListCard.setConfig(sectionConfig("show_redirection_hosts"));
redirectSummaryCard.hass = redirectListCard.hass = hass("de", {[example.entity_id]:redirectExample});
assert.equal(redirectSummaryContent.rows.length, 0);
assert.equal(redirectListContent.rows.length, 1);
assert.ok(!redirectListContent.innerHTML.includes('class="tile"'));
assert.ok(!redirectSummaryContent.innerHTML.includes("redirect.test"));
assert.ok(redirectListContent.innerHTML.includes('class="details redirection-details"'));
assert.ok(redirectListContent.innerHTML.includes("HTTPS"));
redirectListContent.rows[0].open = true;
const summaryBefore = redirectSummaryContent.writes;
const listBefore = redirectListContent.writes;
redirectSummaryCard.hass = redirectListCard.hass = hass("de", {[example.entity_id]:nextRedirect});
assert.equal(redirectSummaryContent.writes, summaryBefore, "summary ignores latency-only changes");
assert.ok(redirectListContent.writes > listBefore);
assert.ok(redirectListContent.rows[0].open);
const changedCounts = structuredClone(nextRedirect);
changedCounts.attributes.overview.redirections.counts.redirection_host_count = 2;
const listAfter = redirectListContent.writes;
redirectSummaryCard.hass = redirectListCard.hass = hass("de", {[example.entity_id]:changedCounts});
assert.ok(redirectSummaryContent.writes > summaryBefore);
assert.equal(redirectListContent.writes, listAfter, "list ignores count-only changes");
// Visual editor separates toggles, including an old configuration.
editor.setConfig({show_redirections:true});
assert.match(editor.shadowRoot.innerHTML, /id="show_redirection_summary" type="checkbox" checked/);
assert.match(editor.shadowRoot.innerHTML, /id="show_redirection_hosts" type="checkbox" checked/);
const redirectionHostToggle = editor.shadowRoot.getElementById("show_redirection_hosts");
redirectionHostToggle.type = "checkbox";
redirectionHostToggle.checked = false;
redirectionHostToggle.change();
assert.deepEqual(editor.lastEvent.detail.config, {show_redirections:true,show_redirection_hosts:false});
console.log("Separate redirection summary/list, legacy configuration, independent expansion and hidden updates passed.");

// Maintenance takes precedence over disabled or stale observations and is counted by HA.
const pausedRedirect = structuredClone(redirectExample);
Object.assign(pausedRedirect.attributes.overview.redirections.hosts[0], {maintenance:true,enabled:false,matches:null,http_status:null,response_ms:null});
Object.assign(pausedRedirect.attributes.overview.redirections.counts, {redirection_enabled_count:0,redirection_online_count:0,redirection_maintenance_count:1,redirection_match_count:0});
redirectSummaryCard.hass = redirectListCard.hass = hass("de", {[example.entity_id]:pausedRedirect});
assert.ok(redirectSummaryContent.innerHTML.includes(dictionaries.de.redirection_maintenance_count_short));
assert.ok(redirectListContent.innerHTML.includes(dictionaries.de.host_maintenance));
assert.match(redirectListContent.innerHTML, /<summary class="host-summary">[\s\S]*?Wartungsmodus[\s\S]*?<\/summary>/);
assert.ok(!redirectListContent.innerHTML.includes(dictionaries.de.redirection_mismatch));
assert.ok(!redirectListContent.innerHTML.includes("8,2 ms"));
console.log("Redirection maintenance display and count passed.");


// Render identical backend statistics for redirects, without creating any data.
const redirectHistory = structuredClone(redirectExample);
redirectHistory.attributes.overview.redirections.hosts[0].statistics =
  structuredClone(historical.attributes.overview.hosts[0].statistics);
redirectListCard.hass = hass("de-DE", {[example.entity_id]:redirectHistory});
assert.ok(redirectListContent.innerHTML.includes("75,5 %"));
assert.ok(redirectListContent.innerHTML.includes("14,7 min"));
assert.ok(redirectListContent.innerHTML.includes("history-bar missing"));
assert.ok(redirectListContent.innerHTML.includes("history-bar failed"));
assert.equal((redirectListContent.innerHTML.match(/<i style="height:/g) || []).length, 1);
assert.ok(redirectListContent.rows[0].open);
const redirectHistoryPaused = structuredClone(redirectHistory);
Object.assign(redirectHistoryPaused.attributes.overview.redirections.hosts[0], {
  maintenance:true, enabled:false, matches:null, response_ms:null, http_status:null
});
redirectListCard.hass = hass("de-DE", {[example.entity_id]:redirectHistoryPaused});
assert.ok(redirectListContent.innerHTML.includes("75,5 %"));
assert.ok(redirectListContent.innerHTML.includes(dictionaries.de.host_maintenance));
const redirectHistoryDisabled = structuredClone(redirectHistoryPaused);
redirectHistoryDisabled.attributes.overview.redirections.probes_enabled = false;
redirectListCard.hass = hass("de-DE", {[example.entity_id]:redirectHistoryDisabled});
assert.ok(!redirectListContent.innerHTML.includes('class="history-table"'));
console.log("Redirection history parity, missing samples, maintenance and disabled checks passed.");


// Both independently configured summary cards use localized section headings.
for (const lang of expected) {
  card.setConfig(sectionConfig("show_summary", "show_redirection_summary"));
  card.hass = hass(lang, {[example.entity_id]:redirectExample});
  assert.ok(content.innerHTML.includes(`<section class="section" data-section="summary"><h3>${dictionaries[lang].proxy_summary}</h3>`));
  assert.ok(content.innerHTML.includes(`<section class="section" data-section="redirection-summary"><h3>${dictionaries[lang].redirection_summary}</h3>`));
}
console.log("Matching localized proxy and redirection summary headings passed.");

const streamExample = structuredClone(redirectExample);
streamExample.attributes.overview.streams = {
  probes_enabled:true,listener_host:"npm.example.test",
  counts:{stream_count:2,stream_enabled_count:2,stream_disabled_count:0,stream_online_count:2,stream_maintenance_count:0,stream_reachable_count:1,stream_failed_count:0,stream_unverified_count:1},
  hosts:[
    {id:1,incoming_port:19080,forwarding_host:"<target>",forwarding_port:5000,tcp_forwarding:true,udp_forwarding:false,enabled:true,nginx_online:true,certificate_id:0,reachable:true,target_reachable:false,response_ms:8.2,statistics:historical.attributes.overview.hosts[0].statistics},
    {id:2,incoming_port:5353,forwarding_host:"dns.test",forwarding_port:53,tcp_forwarding:false,udp_forwarding:true,enabled:true,nginx_online:true,certificate_id:0,reachable:null,target_reachable:null,response_ms:null}
  ],
};
card.setConfig(sectionConfig("show_hosts","show_redirection_hosts","show_stream_summary","show_streams"));
card.hass = hass("de-DE", {[example.entity_id]:streamExample});
assert.deepEqual(content.rows.map(row=>row.dataset.hostId), ["1","redirect-1","stream-1","stream-2"]);
assert.ok(content.innerHTML.includes(dictionaries.de.stream_summary));
assert.ok(content.innerHTML.includes(dictionaries.de.stream_udp_unverified));
assert.ok(content.innerHTML.includes(dictionaries.de.stream_history));
assert.ok(content.innerHTML.includes("75,5 %"));
assert.ok(content.innerHTML.includes("&lt;target&gt;"));
assert.ok(!content.innerHTML.includes("<target>"));
card.setConfig(sectionConfig("show_streams"));
assert.ok(!content.innerHTML.includes('data-section="stream-summary"'));
assert.equal(content.rows.length,2);
assert.equal((content.innerHTML.match(/class="history-table"/g)||[]).length,1,"UDP-only stream has no invented stats");
content.rows[0].open=true;
const pausedStream=structuredClone(streamExample);
Object.assign(pausedStream.attributes.overview.streams.hosts[0],{maintenance:true,enabled:false,reachable:null,target_reachable:null,response_ms:null});
card.hass=hass("de-DE",{[example.entity_id]:pausedStream});
assert.ok(content.innerHTML.includes(dictionaries.de.host_maintenance));
assert.ok(content.rows[0].open);
assert.ok(content.innerHTML.includes("75,5 %"));
const hiddenStream = structuredClone(pausedStream);
hiddenStream.attributes.overview.streams.hosts = null;
card.hass=hass("de-DE",{[example.entity_id]:hiddenStream});
assert.ok(content.innerHTML.includes(dictionaries.de.streams_unavailable));
console.log("Streams: independent cards, TCP history, UDP unknown, maintenance and stale inventory passed.");

// Ports are identifiers, not localized quantities; absent latency is omitted
// from the collapsed stream row, but remains explicitly unknown in its details.
const streamRow = (id) => content.innerHTML.match(
  new RegExp(`<details class="panel host-panel" data-host-id="stream-${id}"[^>]*>([\\s\\S]*?)</details>`)
)[1];
const streamSummary = (id) => streamRow(id).split("</summary>")[0];
for (const lang of expected) {
  card.hass = hass(lang, {[example.entity_id]:streamExample});
  assert.ok(streamSummary(1).includes(`${dictionaries[lang].stream_incoming_port} 19080</span>`));
  assert.ok(streamRow(1).includes(`${dictionaries[lang].stream_forwarding_port}: 5000</div>`));
  assert.match(streamSummary(1), /class="latency"/);
  assert.doesNotMatch(streamSummary(2), /class="latency"|—/);
}
const failedStream = structuredClone(streamExample);
Object.assign(failedStream.attributes.overview.streams.hosts[0], {
  reachable:false, response_ms:null,
});
card.hass = hass("de-DE", {[example.entity_id]:failedStream});
assert.ok(streamSummary(1).includes(dictionaries.de.unreachable));
assert.doesNotMatch(streamSummary(1), /class="latency"|—/);
assert.ok(streamRow(1).includes(`<div class="label">${dictionaries.de.stream_connection_time}</div><span class="value">${dictionaries.de.unknown}</span>`));
card.hass = hass("de-DE", {[example.entity_id]:pausedStream});
assert.doesNotMatch(streamSummary(1), /class="latency"|—/);
const missingPorts = structuredClone(failedStream);
Object.assign(missingPorts.attributes.overview.streams.hosts[0], {
  incoming_port:null, forwarding_port:null,
});
card.hass = hass("de-DE", {[example.entity_id]:missingPorts});
assert.ok(streamSummary(1).includes(`${dictionaries.de.stream_incoming_port} ${dictionaries.de.unknown}</span>`));
assert.ok(streamRow(1).includes(`${dictionaries.de.stream_forwarding_port}: ${dictionaries.de.unknown}</div>`));
console.log("Stream port formatting and optional compact latency passed in all locales.");

const deadExample = structuredClone(streamExample);
deadExample.attributes.overview.dead_hosts = {
  probes_enabled:true,
  counts:{dead_host_count:2,dead_host_enabled_count:2,dead_host_disabled_count:0,dead_host_online_count:2,dead_host_maintenance_count:0,dead_host_match_count:1,dead_host_failed_count:1,dead_host_unverified_count:0},
  hosts:[
    {id:1,domain_names:["404.example.test","<alias>"],enabled:true,nginx_online:true,ssl_forced:false,certificate_id:0,expected_status:404,matches:true,http_status:404,response_ms:8.2,statistics:historical.attributes.overview.hosts[0].statistics},
    {id:2,domain_names:["other.example.test"],enabled:true,nginx_online:true,ssl_forced:true,certificate_id:5,expected_status:404,matches:false,http_status:200,response_ms:5.0}
  ]
};
card.setConfig(sectionConfig("show_hosts","show_redirection_hosts","show_streams","show_dead_host_summary","show_dead_hosts"));
for (const lang of expected) {
  card.hass = hass(lang, {[example.entity_id]:deadExample});
  assert.deepEqual(content.rows.map(row=>row.dataset.hostId), ["1","redirect-1","stream-1","stream-2","dead-1","dead-2"]);
  assert.ok(content.innerHTML.includes(dictionaries[lang].dead_host_summary));
  assert.ok(content.innerHTML.includes(dictionaries[lang].dead_host_matches));
  assert.ok(content.innerHTML.includes(dictionaries[lang].dead_host_mismatch));
  assert.ok(content.innerHTML.includes("&lt;alias&gt;"));
  assert.ok(!content.innerHTML.includes("<alias>"));
}
card.setConfig(sectionConfig("show_dead_hosts"));
card.hass = hass("de-DE", {[example.entity_id]:deadExample});
assert.equal(content.rows.length, 2);
assert.ok(content.innerHTML.includes("75,5 %"));
assert.ok(!content.innerHTML.includes('data-section="dead-host-summary"'));
content.rows[0].open = true;
const pausedDead = structuredClone(deadExample);
Object.assign(pausedDead.attributes.overview.dead_hosts.hosts[0],{maintenance:true,enabled:false,matches:null,http_status:null,response_ms:null});
card.hass=hass("de-DE",{[example.entity_id]:pausedDead});
assert.ok(content.rows[0].open);
assert.ok(content.innerHTML.includes(dictionaries.de.host_maintenance));
assert.ok(content.innerHTML.includes("75,5 %"));
const deadSummary=content.innerHTML.match(/data-host-id="dead-1"[^>]*>([\s\S]*?)<\/summary>/)[1];
assert.doesNotMatch(deadSummary,/class="latency"|—/);
const missingDead = structuredClone(pausedDead);
missingDead.attributes.overview.dead_hosts.hosts = null;
card.hass=hass("de-DE",{[example.entity_id]:missingDead});
assert.ok(content.innerHTML.includes(dictionaries.de.dead_hosts_unavailable));
const emptyDead = structuredClone(missingDead);
emptyDead.attributes.overview.dead_hosts.hosts = [];
card.hass=hass("de-DE",{[example.entity_id]:emptyDead});
assert.ok(content.innerHTML.includes(dictionaries.de.no_dead_hosts));
card.setConfig(sectionConfig("show_hosts"));
const beforeDeadUpdate=content.writes;
card.hass=hass("de-DE",{[example.entity_id]:deadExample});
assert.equal(content.writes,beforeDeadUpdate);
console.log("404 hosts: independent sections, status 404 success, incorrect status, history, maintenance, empty and missing inventory passed.");

// Verified HTTPS errors and certificate names are backend evidence, not inferred.
const tlsHost = {id: 44, domain_names:["nas.example.test"], enabled:true,
  nginx_online:true, certificate_id:5, certificate_name:"<Private CA>",
  probe_scheme:"https", tls_error:"tls_untrusted_ca", http_reachable:false,
  matches:false, http_status:null, response_ms:null, tcp_reachable:true};
for (const lang of expected) {
  card.hass = hass(lang, {[example.entity_id]:deadExample});
  for (const html of [
    card._host(tlsHost, new Set(), true),
    card._redirection(tlsHost, new Set(), true),
    card._deadHost(tlsHost, {probes_enabled:true}, new Set())
  ]) {
    assert.ok(html.includes("HTTPS"));
    assert.ok(html.includes(dictionaries[lang].tls_failed));
    assert.ok(html.includes(dictionaries[lang].tls_untrusted_ca));
    assert.ok(html.includes("&lt;Private CA&gt;"));
    assert.ok(!html.includes("<Private CA>"));
  }
  const incident = card._incident({kind:"http", name:"nas.example.test",
    tls_error:"tls_untrusted_ca", confirmed:true, seconds:0});
  assert.ok(incident.includes(dictionaries[lang].tls_untrusted_ca));
}
console.log("HTTPS protocol, trusted CA errors and escaped certificate names passed.");

// Renewal is opt-in backend evidence, scoped to a confirmed admin action.
const certExample = structuredClone(example);
certExample.attributes.nginx_proxy_insight_instance = "instance-cert";
const certToken = "a".repeat(64);
certExample.attributes.overview.certificates = [
  {id: 5, name: "Test <certificate>", provider: "letsencrypt", expires_on: "2030-01-01T00:00:00Z",
    renewal: {confirmation_token: certToken, busy: false, experimental: true, status: null}},
  {id: 6, name: "Imported", provider: "other", expires_on: "2030-01-01T00:00:00Z"}
];
card.setConfig(sectionConfig("show_certificates"));
const certStates = {[certExample.entity_id]:certExample};
let serviceCalls = [];
let confirmation = false;
let confirmText = "";
window.confirm = (message) => { confirmText = message; return confirmation; };
let finishRenewal;
const service = (...args) => {
  serviceCalls.push(args);
  return new Promise(resolve => { finishRenewal = resolve; });
};
card.hass = {...hass("de-DE", certStates), user:{is_admin:false}, callService:service};
assert.ok(!content.innerHTML.includes("data-renew-certificate"));
await card._renewCertificate(5);
assert.equal(serviceCalls.length, 0);
card.hass = {...hass("de-DE", certStates), user:{is_admin:true}, callService:service};
assert.ok(content.innerHTML.includes('data-renew-certificate="5"'));
assert.ok(!content.innerHTML.includes('data-renew-certificate="6"'));
assert.ok(content.innerHTML.includes("&lt;certificate&gt;"));
await card._renewCertificate(5);
assert.equal(serviceCalls.length, 0);
assert.ok(confirmText.includes(dictionaries.de.renewal_plus_warning));
confirmation = true;
const renewal = card._renewCertificate(5);
assert.equal(serviceCalls.length, 1);
assert.deepEqual(serviceCalls[0], ["nginx_proxy_insight", "renew_certificate", {
  entry_id:"instance-cert", certificate_id:5, confirmation_token:certToken,
  confirm:true, acknowledge_revocation:true,
}]);
assert.ok(content.innerHTML.includes('data-renew-certificate="5" disabled'));
await card._renewCertificate(5);
assert.equal(serviceCalls.length, 1);
finishRenewal();
await renewal;
const busyCert = structuredClone(certExample);
busyCert.attributes.overview.certificates[0].renewal.busy = true;
busyCert.attributes.overview.certificates[0].renewal.status = "running";
card.hass = {...hass("de-DE", {[example.entity_id]:busyCert}), user:{is_admin:true}, callService:service};
assert.ok(content.innerHTML.includes(dictionaries.de.renewal_running));
await card._renewCertificate(5);
assert.equal(serviceCalls.length, 1);
const renewedCert = structuredClone(busyCert);
renewedCert.attributes.overview.certificates[0].renewal.busy = false;
renewedCert.attributes.overview.certificates[0].renewal.status = "renewed";
card.hass = {...hass("de-DE", {[example.entity_id]:renewedCert}), user:{is_admin:true}, callService:service};
assert.ok(content.innerHTML.includes(dictionaries.de.renewal_renewed));
console.log("Certificate renewal: backend opt-in, admin-only control, cancellation, revocation warning, duplicate prevention and status passed.");

const unknownZone = structuredClone(certExample);
unknownZone.attributes.overview.certificate_timezone_required = true;
delete unknownZone.attributes.overview.certificates[0].renewal;
unknownZone.attributes.overview.certificates[0].expires_on = null;
card.hass = {...hass("de-DE", {[example.entity_id]:unknownZone}), user:{is_admin:true}, callService:service};
assert.ok(content.innerHTML.includes(dictionaries.de.certificate_timezone_required));
assert.ok(!content.innerHTML.includes("data-renew-certificate"));
const confirmedZone = structuredClone(unknownZone);
confirmedZone.attributes.overview.certificate_timezone_required = false;
card.hass = {...hass("de-DE", {[example.entity_id]:confirmedZone}), user:{is_admin:true}, callService:service};
assert.ok(!content.innerHTML.includes(dictionaries.de.certificate_timezone_required));
console.log("NPMplus timezone guidance follows backend configuration state.");
