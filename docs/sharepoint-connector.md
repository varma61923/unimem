# SharePoint Site Libraries Connector (Read-Only)

Extends the existing Microsoft Graph `onedrive` connector in [`unimem/connectors/knowledge.py`](../unimem/connectors/knowledge.py) to read SharePoint site document libraries without write permissions.

## Usage

```python
from unimem.connectors import knowledge

# Single file inside a SharePoint document library: "{site_id}/{drive_id}/{item_id}"
result = knowledge.sync(
    root="./mem",
    provider="sharepoint",
    resource="contoso.sharepoint.com,site-guid,web-guid/drive-id/item-id",
    token=os.environ["MS_GRAPH_TOKEN"],
    context=["team:support-tier1"],
    include_permissions=True,  # default: True
    allow_anonymous_links=False,  # default: False (refuses anonymous sharing links)
    replace_snapshot=True,
)
```

Required Microsoft Graph delegated/app **read-only** scopes:
- `Sites.Read.All`
- `Files.Read.All`

## Security Properties
- **Read-only (`GET` only):** Never writes, modifies, or deletes SharePoint files or permissions.
- **Pinned origin & no redirect:** Refuses HTTP redirects so OAuth bearer tokens stay on `https://graph.microsoft.com`.
- **Safe download URL check:** Verifies preauthenticated `@microsoft.graph.downloadUrl` uses `https://` on `sharepoint.com`, `onedrive.com`, or `1drv.com` with no embedded credentials, honors `UNIMEM_OFFLINE`, and **never forwards the bearer token** to the download endpoint.
- **Path validation:** Rejects `.`, `..`, malformed segments, and URL/query injection inside `{site_id}/{drive_id}/{item_id}`.
- **8 MiB response limit** per Graph API response and downloaded file.

## Access Permissions: What Is Preserved vs. Not Enforced

| Capability | Status | Details |
|---|---|---|
| Explicit owner scope in UniMem | **Enforced** | Every ingested snapshot requires an explicit `context` scope list (e.g. `["team:support-tier1"]`). Retrieval always checks scope membership. |
| SharePoint `/permissions` metadata | **Preserved** | Reads the first page (up to 200 entries) of item-level `roles`, `link.scope`, and `grantedToV2` / `grantedToIdentitiesV2` user/group IDs (never tokens) and stores them on the snapshot as `source_permissions`. |
| Anonymous sharing link guard | **Enforced** | Fails closed (`ValueError`) if an item carries an `anonymous` link unless `allow_anonymous_links=True`. |
| Live Entra ID / SharePoint group membership at query time | **Not enforced** | Stored snapshots carry `"acl_enforced_at_query_time": false`. UniMem does **not** automatically mirror dynamic Entra ID group revocations, SharePoint conditional access / Deny policies, or Microsoft Purview IRM/sensitivity-label encryption after ingest. |

For documents with strict per-user ACLs that change frequently, scope each UniMem sync tightly to a single group (`context=["entra-group:<group-id>"]`) and re-run with `replace_snapshot=True` on a schedule so deleted or updated documents retire cleanly.
