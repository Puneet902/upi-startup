# Event contracts

- `envelope.json`: the envelope every event uses (docs/01 §4). Python mirror: `directupi_common.events.EventEnvelope`;
  a test in `libs/py-common` keeps the two in step.
- `<event_type>/v<N>.json`: the payload schema for `event_type` at `schema_version` N, e.g. `order.paid/v1.json`.
  Each file is a JSON Schema (draft 2020-12) with `$id` ending in `/events/<event_type>/v<N>.json`.

## Evolving a schema (CLAUDE.md §5, docs/09 §5)
Every service must stay compatible with N−1 of its neighbours. `make contracts` compares each schema with the git base
(`CONTRACTS_BASE`, default `origin/main`) and fails on breaking changes.

| Allowed in place | Breaking: add `v<N+1>.json` instead |
|---|---|
| New **optional** property | Removing or renaming a property |
| New enum value (consumers must ignore unknown values) | Changing a type, `const`, `format`, `pattern` or a numeric/length limit |
| Descriptions, titles, examples | Adding or removing a `required` entry |
| | Removing an enum value; turning `additionalProperties` off |
| | Deleting a published version file |

Payload schemas should leave `additionalProperties` unset (tolerant readers), so adding optional fields stays safe.
The envelope is closed (`additionalProperties: false`): changing it is a coordinated change across every service.
