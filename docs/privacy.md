# Privacy and install census

Jullix can optionally share an **anonymous install census** so maintainers can see rough active-install counts, version mix, and which features people enable. Sharing is **off by default**. Nothing is sent unless you turn on **Share anonymous usage statistics**, during setup or later in the integration options. Until version 1.15 it was on by default; the update to 1.16 turns it off for everyone, without sending anything.

## Endpoint

Pings go to the same first-party census receiver used by TimeTracker:

`https://analytics.timetracker.drytrix.com/v1/ping`

There is no client shared secret. Admin stats on the receiver stay private.

The receiver looks up a two-letter country from the IP address of the ping, on the server itself, and stores only the country. The IP address is not stored.

## What is sent

Fixed JSON (`schema_version` 3, `app: jullix`), for example:

| Field | Meaning |
|-------|---------|
| `install_id` | Random UUID stored in Home Assistant (not your Jullix site ID) |
| `event` | `first_seen`, daily `heartbeat`, `upgraded`, or `goodbye` on opt-out |
| `app_version` | Integration version from the manifest |
| `install_method` | Always `source` (HACS / custom component) |
| `platform` / `architecture` / `locale` | Coarse OS / language signals |
| `dims.site_count_bucket` | `1`, `2-5`, or `6+` configured sites |
| `dims.use_local` | Whether local Jullix-Direct merge is enabled |
| `dims.ha_version` | Home Assistant `major.minor` |
| `dims.features` | Allowlisted enabled options only |
| `dims.has_battery` / `has_charger` / `has_solar` | Presence flags from local snapshots |

## What is never sent

- API tokens
- Jullix installation UUIDs, names, or addresses
- Hostnames, IPs, or local EMS URLs
- Exact counts beyond coarse buckets
- Free-text notes or emails

## How to enable or disable

In the last step of the setup, or later under **Settings → Devices & services → Jullix → Configure → Share anonymous usage statistics**.

Turning it off, or deleting the integration, sends one best-effort `goodbye` and stops further pings.
