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
  querySelectorAll(selector) {
    assert.equal(selector, "details[data-host-id]");
    return this.rows;
  }
}
globalThis.HTMLElement = class {
  attachShadow() {
    const content = new Content();
    contents.push(content);
    this.shadowRoot = {innerHTML:"", querySelector:()=>content};
  }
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
assert.ok(content.innerHTML.includes(dictionaries.en.unavailable));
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
console.log("Seven complete card dictionaries and rendering regression checks passed.");
