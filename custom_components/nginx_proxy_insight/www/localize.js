/* One locale dictionary per supported language, selected by Home Assistant. */
import de from "./translations/de.js";
import en from "./translations/en.js";
import nl from "./translations/nl.js";
import it from "./translations/it.js";
import fr from "./translations/fr.js";
import pl from "./translations/pl.js";
import es from "./translations/es.js";

export const dictionaries = { de, en, nl, it, fr, pl, es };
export const locale = (hass) => hass?.locale?.language || hass?.language || "en";
export function language(hass) {
  const base = String(locale(hass)).toLowerCase().split(/[-_]/)[0];
  return Object.hasOwn(dictionaries, base) ? base : "en";
}
export function localize(hass, key) {
  return dictionaries[language(hass)][key] ?? en[key] ?? key;
}
