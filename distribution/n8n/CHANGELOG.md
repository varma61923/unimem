# Changelog

## 1.0.0

- Initial release of `n8n-nodes-unimem`:
  - `UniMem` action & AI Agent tool node (`usableAsTool: true`) covering full UniMem Hub & Local Gateway REST APIs
  - `UniMemTrigger` signed webhook trigger with automatic lifecycle management and optional trace hydration
  - `UniMemMemory` AI Agent memory node built on `@n8n/ai-node-sdk` (`BaseChatHistory`, `WindowedChatMemory`, `supplyMemory`)
  - `UniMemApi` credentials supporting Hub API keys, OIDC JWTs, and Local Gateway bearer tokens
