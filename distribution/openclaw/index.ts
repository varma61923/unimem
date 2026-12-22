import {buildJsonPluginConfigSchema, definePluginEntry, type OpenClawPluginApi} from "openclaw/plugin-sdk/plugin-entry";
import {isIncognitoSessionKey} from "openclaw/plugin-sdk/routing";
import manifest from "./openclaw.plugin.json" with {type: "json"};
import {register, type PluginApi} from "./src/plugin.ts";

export default definePluginEntry({
  id: manifest.id,
  name: manifest.name,
  description: manifest.description,
  kind: "memory" as const,
  configSchema: buildJsonPluginConfigSchema(manifest.configSchema as never),
  register(api: OpenClawPluginApi) {
    register(api as unknown as PluginApi, {isIncognito: isIncognitoSessionKey});
  },
});
