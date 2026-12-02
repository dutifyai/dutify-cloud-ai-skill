# Unified Dutify connector

Read [connector compatibility](hub/connector.md) for endpoint, credential, selection and naming rules; that reference is shared with the independently usable Hub skill.

For a new setup:

```json
{
  "mcpServers": {
    "dutify": {
      "url": "https://mcp.dutify.ai/",
      "headers": { "X-API-Key": "<personal key from your secret source>" }
    }
  }
}
```

Use the client's supported secret substitution; the placeholder is not a credential. Leave workspace unset for discovery and pass it on data calls. Confirm `tools/list` includes `pm_get_task` and `hub_list_calls`.

`https://mcp.dutify.ai/unified` is an alias of the same endpoint. Existing Suite configurations on `/mcp` retain URLs, keys and tool names; that route is Suite-only. Hub connections must use `https://mcp.dutify.ai/`, because the separate Hub MCP server (`mcp-hub.dutify.ai`) is retired. Do not change a working Suite configuration unless requested.
