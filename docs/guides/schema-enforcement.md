---
icon: material/file-check-outline
---

# Schema Enforcement

cosalette apps publish to predictable MQTT topics by construction — the framework sets
`{prefix}/{device}/state`, `{prefix}/{device}/set`, and `{prefix}/{device}/availability`
automatically. But the payload _shape_ and the _cross-app contract_ (which topics a
fleet expects to exist) are not enforced.

Schema enforcement fills that gap using **AsyncAPI 3.0.0** documents annotated with
`x-cosalette-*` extensions. The key benefits:

- **Catch regressions before deployment.** A renamed field in one app silently
  breaks consumers in another. A schema validation step in your CI/CD pipeline or
  deploy scripts catches it before the app reaches the broker.
- **Machine-readable contract.** Monitoring tools, code generators, and dashboards can
  discover which topics your fleet produces and what payloads to expect.
- **Zero friction when unused.** The default enforcement mode is `off` — no new
  dependencies, no new topics, no broker configuration.

## Which Extra Do I Need?

cosalette keeps optional features behind extras so a container image installs only
what the app uses. This table covers schema, settings-file and MCP dependencies; most
apps need no optional schema dependencies at runtime.

| Feature | Needs | Install |
| ------- | ----- | ------- |
| Runtime discovery (`app.discovery()`) | nothing | — |
| Schema enforcement with a `.json` schema file, `on_publish` false | nothing | — |
| Schema enforcement with a YAML schema file | PyYAML | `cosalette[schema]` or `cosalette[config-yaml]` |
| Publish-time payload validation (`on_publish: true`) | jsonschema | `cosalette[schema]` |
| `schema dump --format json`, and schema CLI commands reading a `.json` schema and writing JSON/text (`validate`, `check`, `acl`, `ha-discovery --format json`, `openhab`, `monitor`) | nothing | — |
| Schema CLI commands reading YAML, or emitting YAML (`dump` without `--format json`, `init`, `slice`, `ha-discovery --format yaml`) | PyYAML | `cosalette[schema]` or `cosalette[config-yaml]` |
| YAML settings file (`config_file=`, `--config-file`) | PyYAML | `cosalette[config-yaml]` |
| MCP server for AI agents | fastmcp, jinja2, mcp | `cosalette[mcp]` |

Runtime discovery builds its payloads from the app's in-memory AsyncAPI document
(ADR-059), so it never reads a schema file. At startup, schema enforcement checks
only what its configuration uses (ADR-033 amendment): a YAML schema file needs
PyYAML, and jsonschema is needed only when `x-cosalette-enforcement.on_publish` is
`true` (default `false`). A schema file whose name ends in `.json` is parsed with
the standard library `json` module, so it never needs PyYAML; it still needs jsonschema
when `on_publish` is true. A missing dependency fails startup, before MQTT connects,
with a dependency hint. A YAML schema with `on_publish: true` needs both packages, so
install `cosalette[schema]`:

```bash
pip install cosalette[schema]
```

The schema CLI never imports `jsonschema`; that dependency is used only for
publish-time payload validation. Commands that read a `.json` schema and write
JSON or text need neither optional package. PyYAML is needed when a command reads a
YAML schema or emits YAML. `dump` emits YAML by default; `dump --format json` writes
the same document as JSON without PyYAML. `init` and `slice` always emit YAML, and
`ha-discovery --format yaml` does too.

A container image without PyYAML can still generate and use a schema:

```bash
cosalette schema dump --app myapp.app:app --format json > schema.json
cosalette schema openhab schema.json
```

JSON has no NaN or Infinity, so a non-finite float in the document (for example a
`float("inf")` bound) is written as `null` in JSON output. A document key that is not
a string cannot be written as JSON at all; `dump --format json` then exits with a
configuration error and suggests `--format yaml`.

A missing optional dependency is reported with a message and a hint that names the
package first, then the extras that contain it, and the JSON alternative where one
exists:

```text
Error: YAML output requires pyyaml, which is not installed.

Hint: add pyyaml (or the cosalette[schema] or cosalette[config-yaml] extra) to your project dependencies, or use --format json.
```

TOML and JSON settings files need no extra (see
[Configuration — Supported Formats](configuration.md#supported-formats)). For the
MCP server, see [MCP Server](mcp-server.md).

## Quick Start

### 1 — Generate a starter schema from your app

```bash
# Scaffold a schema with x-cosalette extensions included
cosalette schema init --app myapp.app:app > schema.yaml
```

`init` introspects the running app via `app.asyncapi()` and produces a canonical
AsyncAPI 3.0.0 document, then layers on an `x-cosalette-enforcement` scaffold:

```yaml
asyncapi: 3.0.0
info:
  title: thermo2mqtt
  version: 0.1.0
  x-cosalette-contract-version: "2"  # (1)!

x-cosalette-enforcement:             # (2)!
  mode: warn
  on_configure: true
  on_publish: false
  network_level: false

channels:
  temperatureState:
    address: thermo2mqtt/temperature/state
    x-cosalette-app: thermo2mqtt       # (3)!
    x-cosalette-archetype: telemetry
    messages:
      message:
        payload:
          type: object  # (4)!

  setpointCommand:
    address: thermo2mqtt/setpoint/set
    x-cosalette-app: thermo2mqtt
    x-cosalette-archetype: command
    messages:
      message:
        payload:
          type: object

  temperatureAvailability:           # (5)!
    address: thermo2mqtt/temperature/availability
    x-cosalette-app: thermo2mqtt
    messages:
      message:
        payload:
          type: string
          enum: [online, offline]
    bindings:
      mqtt: {qos: 1, retain: true}
    x-cosalette-framework: availability
    x-cosalette-discoverable: false

  # setpointAvailability: same shape, at thermo2mqtt/setpoint/availability

operations:
  publishTemperatureAvailability:
    action: send
    channel:
      $ref: '#/channels/temperatureAvailability'
  publishTemperatureState:
    action: send
    channel:
      $ref: '#/channels/temperatureState'
  receiveSetpointCommand:
    action: receive
    channel:
      $ref: '#/channels/setpointCommand'
```

1. Framework-managed contract-shape version — see [Contract Version Metadata](#contract-version-metadata) below.
2. Enforcement scaffold added by `init` for editing; absent from `dump` output.
3. App-ownership tag emitted from the App registry on every channel — survives
   regeneration, so downstream consumers (e.g. `schema ha-discovery`) resolve the
   owning app without hand-editing.
4. Fallback when no `state_model` or typed return annotation is registered. Add
   properties and constraints by hand, or declare `state_model` on the decorator.
   `@app.telemetry`, `@app.command`, and `@app.device` all accept `state_model=`
   to type their state channels.
5. Framework availability channel, one per device, telemetry, command and named
   stream (contract version `"2"`, ADR-086). It has no archetype, is never a Home
   Assistant / openHAB entity and adds no ACL grant.

!!! tip "`init` vs `dump`"

    Both commands call `app.asyncapi()` under the hood — the output format is
    identical AsyncAPI 3.0.0 with typed payload schemas, archetype and
    app-ownership (`x-cosalette-app`) channel extensions, and
    `x-cosalette-contract-version` in the `info` section.

    - `cosalette schema dump` — outputs the canonical AsyncAPI document. Use this
      to pipe to external tooling (AsyncAPI Studio, documentation generators, or
      for programmatic inspection). `--format json` writes it as JSON, which
      every schema command reads without PyYAML.
    - `cosalette schema init` — same as `dump`, plus an `x-cosalette-enforcement`
      scaffold at the document root. Use this to create a schema you will commit
      and validate against.

### 2 — Add payload constraints

Edit the generated YAML to specify required fields and types:

```yaml
channels:
  temperatureState:
    address: thermo2mqtt/temperature/state
    x-cosalette-app: thermo2mqtt
    x-cosalette-archetype: telemetry
    messages:
      reading:
        payload:
          type: object
          required: [temperature, unit]
          properties:
            temperature:
              type: number
              x-cosalette-consumer:
                device_class: temperature
                unit: "°C"
                display_name: Room Temperature
                state_class: measurement
            unit:
              type: string
              enum: [celsius, fahrenheit]
```

The `x-cosalette-consumer` annotation carries metadata for downstream consumer code
generation (e.g. home automation integrations, dashboard provisioning). It is
optional — omit it if you do not need consumer code generation.

#### Producing the block: the `consumer()` helper

When you author payloads as pydantic models (rather than hand-writing YAML), attach
the block with the typed `consumer()` producer instead of a hand-built dict:

```python
from typing import Annotated

import pydantic
from cosalette.schema import consumer


class TemperatureReading(pydantic.BaseModel):
    temperature: Annotated[
        float,
        pydantic.Field(
            json_schema_extra=consumer(
                device_class="temperature",
                unit="°C",
                display_name="Room Temperature",
                state_class="measurement",
            )
        ),
    ]
```

`consumer(**meta)` returns `{"x-cosalette-consumer": {...}}` ready to pass to
`Field(json_schema_extra=...)`. Its keyword arguments are typo-checked under a
type checker (ty/pyright) at author time against `ConsumerMeta`, whose key set
(`display_name`, `device_class`, `unit`, `state_class`, `icon`, `read_only`) is
the single source of truth shared with the `ConsumerMetadata` reader. This is a
static check only: at runtime the reader silently ignores unknown keys. The block
rides on the field, so it survives schema
regeneration via `TypeAdapter(model).json_schema()` and feeds the Home Assistant /
OpenHAB discovery generators. See `cosalette ai help consumer`.

#### Semantic presets: `temperature()` and `percent()`

Many fields share a fixed set of metadata keys, differing only in the
`display_name`. `cosalette.schema.temperature()` and `cosalette.schema.percent()`
wrap `consumer()` for the two most common shapes:

```python
from typing import Annotated

import pydantic
from cosalette.schema import percent, temperature


class BoilerState(pydantic.BaseModel):
    flow_temperature: Annotated[
        float, pydantic.Field(json_schema_extra=temperature("Flow Temperature"))
    ]
    modulation: Annotated[int, pydantic.Field(json_schema_extra=percent("Modulation"))]
    pump_speed: Annotated[
        int,
        pydantic.Field(json_schema_extra=percent("Pump Speed", icon="mdi:pump")),
    ]
```

`temperature(display_name)` returns `consumer(display_name=..., device_class="temperature",
unit="°C", state_class="measurement")`. `percent(display_name, *, icon=None)` returns
`consumer(display_name=..., unit="%", state_class="measurement")`, adding `icon` only
when supplied — omitted, not `None`, when left out — so the output matches a
hand-written block exactly.

#### Platform overrides: `ha_discovery()` and `openhab()`

`x-cosalette-ha-discovery` and `x-cosalette-openhab` (below) have their own typed
producers, mirroring `consumer()`'s pattern. Because a field usually needs
`consumer()` plus one or both override producers, combine them with `merge()` —
`Field(json_schema_extra=...)` accepts only one dict:

```python
from typing import Annotated

import pydantic
from cosalette.schema import consumer, ha_discovery, merge, openhab


class BulbState(pydantic.BaseModel):
    hsb: Annotated[
        list[int],
        pydantic.Field(
            json_schema_extra=merge(
                consumer(display_name="HSB"),
                openhab(
                    item_type="Color",
                    channel_type="color",
                    channel_params={"colorMode": "HSB"},
                ),
            )
        ),
    ]
    state: Annotated[
        bool,
        pydantic.Field(
            json_schema_extra=merge(
                consumer(display_name="Desk Lamp"),
                ha_discovery(extra={"schema": "json", "optimistic": False}),
            )
        ),
    ]
```

`ha_discovery(**meta)` and `openhab(**meta)` are typo-checked against
`HaDiscoveryMeta` / `OpenHabMeta`, the single source of truth shared with the
`HaDiscoveryOverrides` / `OpenHabOverrides` readers. Each also carries open,
untyped passthrough fields — `extra` on `ha_discovery()`, `channel_params` and
`thing_params` on `openhab()` — for platform keys the curated fields don't
reach; all are merged in last, so they can add a new key or override a computed
default (e.g. the `switch` channel's default `on`/`off`, or the Thing's computed
`availabilityTopic`). `merge()` raises `ValueError` if two blocks carry the same
extension key. See `cosalette ai help consumer-overrides`, ADR-056 and ADR-079.

### 3 — Validate the schema document

```bash
cosalette schema validate schema.yaml
```

```text
✅ Schema validated: thermo2mqtt v0.1.0
   AsyncAPI version: 3.0.0
   Channels: 2
   Schema type: single-app
```

This checks structure and cosalette-specific extension syntax. It does **not** run the
app — it validates the schema file alone.

### 4 — Check app registrations against the schema

```bash
cosalette schema check --app thermo2mqtt.app:app --schema schema.yaml
```

```text
Schema: schema.yaml (v0.1.0)
App:    thermo2mqtt

✓ temperature — OK
✓ setpoint — OK

Result: 0 violations, 2 compliant
Exit code: 0
```

If a device is missing or a scope rule is violated, `check` exits with code 1 and
prints the violation:

```text
✗ setpoint — MISSING
    Schema expects device 'setpoint' but no registration found

Result: 1 violations, 1 compliant
Exit code: 1
```

### 5 — Enable enforcement in the app

Schema enforcement is configured through the framework's nested settings model under
the `schema` key. The two relevant fields are:

| Settings field | Env var | Description |
|---|---|---|
| `schema.path` | `SCHEMA__PATH` | Path to the AsyncAPI schema file. |
| `schema.enforcement` | `SCHEMA__ENFORCEMENT` | Runtime mode: `off`, `warn`, or `strict`. |

Set them in your `.env` file (or environment):

```env
SCHEMA__PATH=/etc/cosalette/thermo2mqtt-schema.yaml
SCHEMA__ENFORCEMENT=warn
```

Or in a settings subclass if you prefer code-level defaults:

```python
from cosalette import App, Settings
from cosalette._settings import SchemaSettings


class MySettings(Settings):
    schema_: SchemaSettings = SchemaSettings(
        path="/etc/cosalette/thermo2mqtt-schema.yaml",
        enforcement="warn",
    )


app = App(name="thermo2mqtt", settings_class=MySettings)
```

!!! note
    The `x-cosalette-enforcement` block inside the schema file is treated as **metadata**
    (used by `cosalette schema validate` and `check` commands). The runtime enforcement
    mode is always set through `Settings`, not read from the YAML at startup.

---

## Enforcement Modes

| Mode | Behaviour |
|------|-----------|
| `off` | No validation. Zero dependencies required. Default. |
| `warn` | Log violations, continue running. Safe for production. |
| `strict` | Fail startup on violation. Use in CI and staging. |

Configure in the schema file:

```yaml
x-cosalette-enforcement:
  mode: warn          # off | warn | strict
  on_configure: true  # validate device registrations at startup
  on_publish: false   # validate payload shape at publish time (dev only)
  network_level: false
```

!!! tip "Recommended progression"

    1. Start with `mode: warn` to discover violations without breaking production.
    2. Move to `mode: strict` in CI (`schema check` exit code 1 fails the deploy).
    3. Enable `on_publish: true` in a dev/staging environment to catch payload errors
       during testing.

---

## Network-Level Schema

For a fleet of multiple cosalette apps, a **network-level schema** defines the entire
MQTT topology in one file. Each app validates against its own slice.

### When to use it

A network schema is the primary use case for cross-app validation:

- One app renames a topic → the network schema flags it; the deploy is blocked before
  the change reaches the broker.
- An app adds a new channel → `cosalette schema check` reports it as "extra" (not a
  violation) so you can decide whether to promote it to the schema.
- A CI/CD gate validates all apps in a single step before any of them are deployed.

### Network schema structure

```yaml
asyncapi: 3.0.0
info:
  title: My MQTT Network
  version: 1.0.0

x-cosalette-enforcement:
  mode: warn
  network_level: true   # marks this as a network-level schema

channels:
  thermoTemperatureState:
    address: thermo2mqtt/temperature/state
    x-cosalette-app: thermo2mqtt           # channel belongs to this app
    x-cosalette-archetype: telemetry
    messages:
      reading:
        payload:
          type: object
          required: [temperature]
          properties:
            temperature:
              type: number

  airsenseAirQualityState:
    address: airsense2mqtt/airquality/state
    x-cosalette-app: airsense2mqtt
    x-cosalette-archetype: telemetry
    messages:
      reading:
        payload:
          type: object
          required: [co2, humidity]
          properties:
            co2:
              type: integer
            humidity:
              type: number

```

### Extract an app's slice

The `slice` command filters a network schema to a single app's channels:

```bash
cosalette schema slice --network /etc/cosalette/network-schema.yaml --app thermo2mqtt
```

```yaml
asyncapi: 3.0.0
info:
  title: thermo2mqtt
  version: 2.0.0

x-cosalette-enforcement:
  mode: warn
  on_configure: true
  on_publish: false
  network_level: false

channels:
  thermoTemperatureState:
    address: thermo2mqtt/temperature/state
    x-cosalette-app: thermo2mqtt
    x-cosalette-archetype: telemetry
    ...
```

You can pipe this directly to a file or use it for per-app validation:

```bash
cosalette schema slice \
  --network /etc/cosalette/network-schema.yaml \
  --app thermo2mqtt > /etc/cosalette/thermo2mqtt-schema.yaml
```

### Check against a network schema

`check` automatically filters the network schema to the app's slice:

```bash
cosalette schema check \
  --app thermo2mqtt.app:app \
  --schema /etc/cosalette/network-schema.yaml
```

The command detects `network_level: true`, extracts the `thermo2mqtt` slice, and
validates the app's registrations against it. No separate `slice` step needed.

### Reference schema

See
[`docs/assets/reference-network-schema.yaml`](../assets/reference-network-schema.yaml)
for a complete annotated example covering a three-app smart-home fleet
(`thermo2mqtt`, `airsense2mqtt`, `solarray2mqtt`) with telemetry, command, and fleet-wide
availability channels.

---

## Deployment Integration

`cosalette schema check` is a standard subprocess that exits **0** on compliance and
**1** on violations, so it integrates cleanly into any deploy toolchain.

### Shell / CI scripts

The simplest form — run before starting each app:

```bash
cosalette schema check \
  --app myapp.app:app \
  --schema /etc/cosalette/network-schema.yaml || exit 1

# Start the app only if validation passed
myapp start
```

This works in any environment: bare-metal init scripts, Docker entrypoints, GitHub
Actions steps, GitLab CI jobs, or Makefile targets.

### GitHub Actions example

```yaml
- name: Validate schema
  run: |
    cosalette schema check \
      --app myapp.app:app \
      --schema schemas/network-schema.yaml
```

### Ansible example

For teams using Ansible to manage hosts, the pattern below deploys the schema file
first and validates before starting the service:

```yaml
# tasks/deploy-myapp.yml

- name: Deploy network schema
  ansible.builtin.copy:
    src: files/network-schema.yaml
    dest: /etc/cosalette/network-schema.yaml
    mode: "0644"

- name: Validate myapp against network schema
  ansible.builtin.command:
    cmd: >
      cosalette schema check
        --app myapp.app:app
        --schema /etc/cosalette/network-schema.yaml
  changed_when: false
  failed_when: result.rc != 0
  register: result

- name: Start myapp service
  ansible.builtin.systemd:
    name: myapp
    state: started
  when: result.rc == 0
```

The exit-code contract is the same regardless of toolchain — `check` failing blocks the
next step.

---

## x-cosalette Extension Reference

### Channel-level extensions

| Extension | Type | Description |
|-----------|------|-------------|
| `x-cosalette-app` | `string` | App name that owns this channel. Emitted automatically on every channel by `app.asyncapi()` (and therefore `schema dump` / `schema init`) from the App registry, so it survives regeneration. Consumers resolve the owning app via this tag (e.g. `schema ha-discovery`); required for network schemas. |
| `x-cosalette-archetype` | `string` | One of `device`, `telemetry`, `command`, `stream`. |
| `x-cosalette-scope` | `string` | `all_apps` — channel is shared across all apps (e.g. availability). |
| `x-cosalette-coalescing-group` | `string` | [Coalescing group](../concepts/telemetry.md#coalescing-groups) this channel belongs to. |
| `x-cosalette-requires` | `list` | Capability tag requirements (see ADR-014). |
| `x-cosalette-summary` | `string` | Human-readable summary of the channel's purpose. Emitted when a `summary=` argument is supplied to the decorator. |
| `x-cosalette-behavior` | `list` | Behavioral properties of the channel (e.g. ordering guarantees, idempotency). Emitted when a `behavior=` argument is supplied to the decorator. |
| `x-cosalette-effects` | `list` | Side effects produced when a message is received on this channel. Emitted when an `effects=` argument is supplied to the decorator. |
| `x-cosalette-discoverable` | `boolean` | `false` marks the channel intentionally **not** a Home Assistant / openHAB entity (ADR-073). Set via `discoverable=False` on `@app.telemetry`/`@app.command`/`@app.device`; a `@app.command`/`@app.device` that emits paired `/set` and `/state` channels also accepts `discoverable="command"` / `"state"` to opt out only one channel (ADR-074), which still emits a plain per-channel boolean here. Emitted only when `false`, so default documents are byte-identical. Excludes the channel from `schema ha-discovery`/`openhab` and the per-channel discovery gate. |
| `x-cosalette-framework` | `string` | Marks a channel the framework owns rather than an app registration. Currently only `availability`: one channel per device, telemetry, command and named stream (ADR-086). Such a channel has no `x-cosalette-archetype` and always carries `x-cosalette-discoverable: false`. `schema ha-discovery`/`openhab` skip it, `schema acl` grants it through the fixed availability wildcards, and it contributes no device names. Parsed into `ChannelSchema.framework_role` and preserved by `schema slice`. |

### Payload-level extensions (whole payload model)

| Extension | Type | Description |
|-----------|------|-------------|
| `x-cosalette-ha-discovery.entities` | `list` | Composite Home Assistant entities spanning the whole payload model, produced by `ha_entities(ha_entity(...))` on the model's `pydantic.ConfigDict(json_schema_extra=...)` — not a field. See [Composite entities](#composite-entities) below. |

### Property-level extensions

| Extension | Type | Description |
|-----------|------|-------------|
| `x-cosalette-consumer` | `object` | Consumer metadata for downstream integration code generation (home automation, dashboards, etc.). |
| `x-cosalette-consumer.device_class` | `string` | Semantic device class consumed by integrations (e.g. `temperature`, `battery`). |
| `x-cosalette-consumer.unit` | `string` | Unit string for display in consumer integrations. |
| `x-cosalette-consumer.display_name` | `string` | Human-readable name for the property. |
| `x-cosalette-consumer.state_class` | `string` | `measurement`, `total`, `total_increasing`. |
| `x-cosalette-ha-discovery` | `object` | Home Assistant MQTT discovery overrides. |
| `x-cosalette-ha-discovery.component` | `string` | HA component type override (e.g. `sensor`, `binary_sensor`, `switch`). Auto-inferred from archetype + JSON type when absent. |
| `x-cosalette-ha-discovery.value_template` | `string` | Jinja2 value template. Default: `{{ value_json.<name> }}`. |
| `x-cosalette-ha-discovery.command_template` | `string` | Jinja2 command template for command channels. |
| `x-cosalette-ha-discovery.expire_after` | `integer` | Seconds after which HA marks the entity unavailable. |
| `x-cosalette-ha-discovery.extra` | `object` | Open passthrough for HA platform keys the curated fields don't cover (e.g. `schema`, `optimistic`, `supported_color_modes`). Merged into the payload last, so it can also override a curated key. |
| `x-cosalette-openhab` | `object` | OpenHAB configuration overrides. |
| `x-cosalette-openhab.item_type` | `string` | OpenHAB item type override (e.g. `Number:Temperature`, `Dimmer`). |
| `x-cosalette-openhab.label` | `string` | Display label override. |
| `x-cosalette-openhab.groups` | `list` | OpenHAB group memberships. |
| `x-cosalette-openhab.tags` | `list` | OpenHAB semantic tags (e.g. `Measurement`, `Temperature`). |
| `x-cosalette-openhab.channel_type` | `string` | OpenHAB `.things` channel type override (e.g. `color`, `dimmer`). Auto-inferred from JSON type when absent. |
| `x-cosalette-openhab.channel_params` | `object` | Open passthrough for `.things` channel parameters (e.g. `colorMode`, `min`/`max`/`step`). Merged into the channel last, so it can also override a computed parameter such as `on`/`off`. |
| `x-cosalette-openhab.thing_params` | `object` | Open passthrough for Thing-level `.things` parameters. Merged into the Thing's `[ ... ]` bracket last, so it can add a binding parameter or override the computed `availabilityTopic` / `payloadAvailable` / `payloadNotAvailable` (ADR-079). |

### Document-level enforcement config

```yaml
x-cosalette-enforcement:
  mode: warn          # off | warn | strict
  on_configure: true  # validate at startup
  on_publish: false   # validate payload at publish time
  network_level: false
```

### Info-level metadata

| Extension | Type | Description |
|-----------|------|-------------|
| `x-cosalette-contract-version` | `string` | Contract-shape version managed by the framework. Present in every document produced by `app.asyncapi()`. |
| `x-cosalette-topic-prefix` | `string` | MQTT topic prefix (`settings.mqtt.topic_prefix`) the channel addresses were composed from (ADR-072). Emitted only when it differs from the app name; when absent, readers fall back to `info.title`. Transport metadata only — it never affects `x-cosalette-app` ownership. |

---

## Contract Version Metadata

`x-cosalette-contract-version` appears in the `info` section of every AsyncAPI
document generated by `app.asyncapi()` (and therefore by `cosalette schema dump`,
`cosalette schema init`, `cosalette manifest`, and the `cosalette_manifest` MCP tool):

```yaml
info:
  title: myapp
  version: 1.2.0
  x-cosalette-contract-version: "2"
```

This value tracks the **shape of the generated document** independently from the
application version. Its semantics:

| Scenario | Action |
|----------|--------|
| Application version bumped | `info.version` changes; `x-cosalette-contract-version` unchanged. |
| cosalette releases a breaking change to the AsyncAPI output structure (new required top-level key, renamed channel fields, etc.) | `x-cosalette-contract-version` is bumped. |
| New optional extensions added (e.g. a new `x-cosalette-*` field) | No bump — backwards compatible. |

Version history:

| Version | Change |
|---------|--------|
| `"1"` | Initial contract shape. |
| `"2"` | Adds one framework availability channel (`x-cosalette-framework: availability`) and its `publish…Availability` operation per device, telemetry, command and named stream ([ADR-086](../adr/ADR-086-framework-availability-channels-in-the-generated-asyncapi-document.md)). Every generated document changes, so regenerate committed baselines. |

**Migration guidance:** When `x-cosalette-contract-version` increases after a
cosalette upgrade, re-run `cosalette schema dump` to regenerate your committed
schema baseline. The [CHANGELOG](https://github.com/ff-fab/cosalette/blob/main/CHANGELOG.md) documents every bump with a
description of the structural change. Hand-maintained schema files (`schema.yaml`)
are not affected — they are only validated against the running app, not regenerated
automatically.

---

## Topic Prefix and Channel Addresses

A channel's `address` is **transport**: it is composed from the resolved MQTT
topic prefix, `settings.mqtt.topic_prefix or App(name=...)` — the same
resolution the runtime performs. A channel's `x-cosalette-app` (and
`info.title`) is **identity**: always the app name, never the prefix. The two
are never interchangeable (see
[ADR-072](../adr/ADR-072-prefix-aware-asyncapi-generation-and-the-identity-vs-address-split.md)).

There are two ways to make `dump` / `init` emit the deployment's real
addresses:

```bash
# 1. Resolve it from settings (runs the app's configure hooks):
cosalette schema dump --app myapp.app:app --resolve-settings --env-file prod.env

# 2. State it outright (no configure hooks, no settings files):
cosalette schema dump --app myapp.app:app --topic-prefix house/wiz
```

`--topic-prefix` exists for CI gates that must not execute application code
beyond the import. When both flags are given, the explicit `--topic-prefix`
wins for the prefix, while `--resolve-settings` still runs the
configure/expand lifecycle so [ADR-023](../adr/ADR-023-on-configure-lifecycle-phase.md)
callable `name=` registrations are expanded. Multi-segment prefixes
(`house/wiz`) are supported; MQTT wildcards are rejected. The prefix changes
addresses only — identity, and therefore Home Assistant `object_id` /
`unique_id`, is unaffected. To run several instances of one app, see
[Several instances of one app](#several-instances-of-one-app).

---

## Generating the Document from Python

`cosalette.schema.resolved_asyncapi()` is an async function that returns the document
`cosalette schema dump --resolve-settings` writes, as a dict. Use it in tests and
build scripts that already import the app, instead of running the CLI and parsing
its output:

```python
from cosalette.schema import (
    SchemaBuildError,
    resolved_asyncapi,
    resolved_asyncapi_sync,
)

from myapp.app import app

doc = await resolved_asyncapi(app, env_file="prod.env")
# Same as: cosalette schema dump --app myapp.app:app --resolve-settings \
#          --env-file prod.env --format json
```

For a script that has no running event loop, call
`resolved_asyncapi_sync(app, ...)` with the same keyword arguments.

It takes the inputs of `dump --resolve-settings`: `env_file=` (`--env-file`),
`config_file=` (`--config-file`) and `topic_prefix=` (`--topic-prefix`). For the
same app and inputs the dict equals the parsed `--format json` output. Without
`env_file=`, a `.env` file in the working directory is read if it exists, as the
CLI does.

The app is not modified. Settings-derived
([ADR-023](../adr/ADR-023-on-configure-lifecycle-phase.md)) `name=` and `topic=`
specs are expanded on copies of its registrations, so `app.asyncapi()` still
describes the unresolved app and repeated calls return equal documents. Adapter
factories and `on_configure` hooks do run, since resolution depends on them;
adapters are resolved in dry-run mode, and no store or adapter lifecycle is
entered.

Failures are raised, not printed:

| Exception | When |
|-----------|------|
| `cosalette.SettingsLoadError` | `env_file` or `config_file` does not exist, or the config file cannot be parsed. |
| `pydantic.ValidationError` | The Settings are invalid, or `topic_prefix` is not a valid MQTT topic prefix. |
| `cosalette.schema.SchemaBuildError` | Two registrations resolve to the same name, a `persist=` telemetry handler survives without a store, or a settings-derived name cannot be expanded. |

An exception raised by an adapter factory or a configure hook propagates
unchanged. The CLI stays the primary interface: the function follows it
([ADR-051](../adr/ADR-051-settings-aware-schema-pipeline-for-settings-derived-entity-names.md)).

---

## CLI Reference

| Command | Description |
|---------|-------------|
| `cosalette schema validate <file>` | Validate schema document structure. |
| `cosalette schema check --app module:attr --schema <file>` | Check app registrations against schema (CI gate). |
| `cosalette schema dump --app module:attr [--topic-prefix PREFIX] [--format yaml\|json]` | Generate the canonical AsyncAPI 3.0.0 document via `app.asyncapi()` (typed schemas, archetype extensions, contract-version), as YAML (default) or JSON. `--format json` needs no PyYAML. |
| `cosalette schema init --app module:attr [--topic-prefix PREFIX]` | Generate starter schema with cosalette extensions (for editing). |
| `cosalette schema slice --network <file> --app <name>` | Extract one app's slice from a network schema. |
| `cosalette schema ha-discovery <file> [--prefix PREFIX] [--format json\|yaml] [--instance-id ID]` | Generate Home Assistant MQTT discovery payloads. |
| `cosalette schema openhab <file> [--broker-uid UID] [--output things\|items\|both] [--instance-id ID]` | Generate OpenHAB `.things` / `.items` configuration. |
| `cosalette schema acl <file> [--format FORMAT]` | Generate broker ACL configuration. |
| `cosalette schema monitor <file> [--broker HOST:PORT] [--timeout SECS]` | Monitor fleet schema compliance via MQTT. |

---

## Consumer Code Generation

Properties annotated with `x-cosalette-consumer` can be transformed into
consumer platform configurations automatically.  This eliminates
hand-maintaining discovery payloads and configuration files — the AsyncAPI
schema becomes the single source of truth.

### Home Assistant MQTT Discovery

Generate HA discovery payloads that Home Assistant accepts via its MQTT
discovery protocol:

```bash
cosalette schema ha-discovery network.yaml
```

Output is a JSON array of `{topic, config}` objects — one per annotated
property.  Each object contains the discovery topic and the full config
payload.  Publish these as retained messages and HA will auto-create entities.

**Component inference:** When `x-cosalette-ha-discovery.component` is not set,
the component is inferred from archetype and JSON schema type:

| Archetype | JSON Type | Component |
|-----------|-----------|---------------|
| telemetry | number | `sensor` |
| telemetry | boolean | `binary_sensor` |
| command | boolean | `switch` |
| command | integer / number | `number` |
| command | string + enum | `select` |
| command | string | `text` |

Optional fields (`int | None`, emitted as `anyOf: [T, null]`) infer from their
non-null variant `T` rather than degrading to `sensor`/`string`.

**Command entities publish a JSON envelope.** cosalette's wire format is one
JSON object per channel, so a command entity gets a `command_template` of
`{"<prop>": {{ value }}}` (string properties are quoted) unless you supply an
explicit `command_template`.  Command entities also carry a `_cmd` suffix in
their `object_id` / `unique_id` / discovery topic so a state entity and a
command entity for the same device and property never collide.  State entities
keep their bare identifiers, so existing read-only apps are unaffected.

**Schema constraints are honoured.** `number` entities emit `min` / `max` /
`step` from `minimum` / `maximum` / `multipleOf`; `select` entities emit
`options` from `enum`; array properties render via a `join` filter
(`{{ value_json.rgb | join(',') }}`).  Keys the target platform rejects are
dropped — a `binary_sensor` does not receive `unit_of_measurement` or
`state_class`.

**`read_only`** forces a read-only component (`binary_sensor` / `sensor`) and
emits a `state_topic` only, never a `command_topic`.

### Composite entities

The overrides above still produce **one HA entity per property**. For a single
entity spanning several JSON fields — a `light` with `state` + `brightness` +
`color_temp`, a `climate`, a `cover` with position — declare it on the payload
**model**, not a field, with `ha_entities(ha_entity(...))`:

```python
from typing import Annotated
import pydantic
from cosalette.schema import consumer, ha_entities, ha_entity


class BulbState(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(
        json_schema_extra=ha_entities(
            ha_entity(
                component="light",
                name="Desk Lamp",
                extra={
                    "schema": "json",
                    "brightness": True,
                    "supported_color_modes": ["color_temp", "hs"],
                },
            ),
        )
    )

    state: Annotated[bool, pydantic.Field(json_schema_extra=consumer())]
    brightness: Annotated[int, pydantic.Field(json_schema_extra=consumer())]
```

A channel whose payload model declares `ha_entities` skips per-property scalar
generation **entirely** for that channel — the composite entity replaces the
scatter, it does not add to it.

!!! warning "Composites are Home Assistant-only"

    `cosalette schema openhab` never reads `ha_entities()` (ADR-057). A channel
    whose only entity is a composite therefore generates **empty** openHAB
    output and fails the per-channel discovery gate — `schema ha-discovery`
    exits 0 for the same document. If you target openHAB too, give the channel
    per-property `consumer()` annotations on single-valued properties as well,
    or mark it `discoverable=False` when it is Home Assistant-only — noting that
    the opt-out is currently all-or-nothing across targets, so it removes the
    channel from `schema ha-discovery` as well.

`component` selects a real payload builder, not just a topic segment:

| Component | Builder default |
|-----------|------------------|
| `light` | `schema: "json"` — HA's MQTT JSON light schema reads/writes the retained body directly, matching cosalette's own wire format. |
| `climate` | Drops the generic `state_topic` / `command_topic` — HA's MQTT climate has no single one; every capability needs its own `<x>_state_topic` / `<x>_command_topic` pair, supplied via `extra`. |
| `cover` | Keeps the inherited `state_topic` / `command_topic` — a plain open/close/stop cover accepts them natively. |
| anything else | No extra defaults; `state_topic` / `command_topic` are set from channel direction as usual. |

`extra` is merged last, same override-last semantics as `ha_discovery().extra`.

A `device` archetype channel with `payload_model=` emits a paired `/state`
(send) and `/set` (receive) channel sharing one model — the entity's two topic
halves are merged into one config automatically rather than emitted twice,
each incomplete.

To surface a list or object payload as Home Assistant attributes, set
`json_attributes_template` in `extra`. cosalette then defaults
`json_attributes_topic` to the entity's own state topic (ADR-075) — HA ignores
the template without a topic, and because the default is the channel's resolved
address, a model-level spec shared by callable-named (`name=`) channels names
each channel's own topic instead of hard-coding one. An explicit
`json_attributes_topic` in `extra` still wins. HA requires the template to render
a JSON **object** (attribute-name → value), so a bare list must be wrapped under
a key. This lets a `list` payload expose its contents as attributes, not just a
count:

```python
ha_entity(
    component="sensor",
    name="birthday",
    extra={
        "value_template": "{{ value_json.events | length }}",
        "json_attributes_template": "{{ {'events': value_json.events} | tojson }}",
    },
)  # json_attributes_topic defaults to the channel's /state address
```

See ADR-057 for the full design rationale.

**Example:**

```yaml
# In your AsyncAPI schema
temperature:
  type: number
  x-cosalette-consumer:
    device_class: temperature
    unit: '°C'
    display_name: 'Heating Water Temperature'
    state_class: measurement
  x-cosalette-ha-discovery:
    expire_after: 300
```

Produces a discovery payload at
`homeassistant/sensor/<app>/<device>_temperature/config` with `device_class`,
`unit_of_measurement`, `state_class`, `value_template`, and `expire_after`
fields set correctly.

### Availability and device modelling

Every generated HA entity (scalar or composite) carries availability, an
`origin` block, and a `device` block modelled on the *resolved device*, not
the app:

- **Availability** mirrors the ADR-012 rule the runtime `HealthReporter` uses.
  A resolved device gets `availability` (a list combining its own
  `{app}/{device}/availability` topic with the app-level `{app}/status`
  heartbeat/LWT topic) and `availability_mode: "all"`, so the entity shows
  unavailable if either the device or the app process goes down — closing the
  gap where an app crash only flips `{app}/status`, leaving per-device
  topics stuck at a stale `"online"`. An app with no named devices (a
  single-device app publishing directly to `{app}/state`) gets the simpler
  `availability_topic: "{app}/availability"` instead.
- **`device`** is one HA device per resolved device
  (`identifiers: ["cosalette_<app>_<device>"]`), linked to an app-level
  bridge device via `via_device`, instead of collapsing every entity in an
  app into a single HA device.
- **`origin`** (`{name: <app>, sw_version: <app_version>}`) is added to every
  payload for free — HA surfaces it in entity diagnostics.
- A synthetic diagnostic `binary_sensor` (`device_class: connectivity`,
  sourced from `{app}/status`) is emitted once per app that has at least one
  named device. HA's device registry does not create a device purely from a
  `via_device` reference — this entity is what makes the bridge device (and
  therefore `via_device`) actually appear in Home Assistant.

See ADR-058 for the full design rationale.

openHAB gets the same signal through a different mechanism — see
[OpenHAB availability](#openhab-availability) below.

### Excluding a channel from discovery

Not every channel is a consumer entity. A diagnostic counter or an internal
event feed published as telemetry has no place in Home Assistant. Declare that
intent at registration with `discoverable=False`:

```python
@app.telemetry("diagnostics", interval=60, discoverable=False)
async def diagnostics() -> dict:
    return {"loop_lag_ms": measure()}
```

The channel is then excluded from `schema ha-discovery` / `schema openhab`
output and emits `x-cosalette-discoverable: false` on its generated channel —
only when set, so a document with no opt-outs is byte-identical to one generated
before ADR-073. This is the durable, author-controlled replacement for
hand-editing the archetype, which `schema dump` erases on the next regeneration.

A `@app.command` with both `payload_model` and `state_model` — or a
`@app.device` with `payload_model` — emits **two** channels: a `/set` command
channel and a `/state` channel. `discoverable=False` opts out both. To opt out
only one, pass `discoverable="state"` (keep the `/state` channel, hide the `/set`
command channel) or `discoverable="command"` (the reverse). This is the correct
shape for a command whose paired read-only state is an entity while the command
itself is intentionally not — before ADR-074, `discoverable=False` deleted the
working state entity along with the command:

```python
@app.command(
    "display",
    payload_model=DisplayCommand,
    state_model=DisplayState,
    discoverable="state",
)
async def display(payload: DisplayCommand) -> DisplayState: ...
```

The literal resolves to a per-channel boolean at generation time, so the emitted
`x-cosalette-discoverable` stays a plain boolean and the loader round-trip is
unchanged.

The discovery **gate** is evaluated per channel: `schema ha-discovery` /
`schema openhab` exit non-zero and name every consumer-visible channel that
produces no entity — one annotated channel no longer covers for an
un-annotated sibling. The message distinguishes three causes: annotations that
were present but skipped (array items, or a top-level array-of-objects — for
Home Assistant, declare a channel-level `ha_entities()` composite); a composite
that *is* declared but which the target does not render (openHAB only — see the
warning above); and channels with no annotations at all (add
`consumer()`/`ha_entities()`, or mark the channel `discoverable=False`).

A top-level **array-of-objects** property (`events: list[Event]`) produces no
scalar entity: like an array *item*, the array itself has no single value, so a
`value_json.events | join(',')` render would be an invalid Python repr that Home
Assistant drops once the list crosses its 255-character state limit. An array of
*scalars* still renders `join(',')`.

**Typed value aggregates (ADR-076).** The durable, cross-target remedy is to give
the array a single value with `consumer(aggregate=...)`. From one declaration
naming no target, each generator renders in its own vocabulary — openHAB
`transformationPattern="JSONPATH:$.events.length()"`, Home Assistant
`value_template: {{ value_json.events | length }}`. `count` is valid on any array;
`min`/`max`/`avg`/`sum` reduce an array of *numbers* and are rejected at
generation time on a non-numeric array. A bare count leaves `unit` unset, so
openHAB resolves it to a `DecimalType` Number. On openHAB a missing key discards
the message and the Item keeps its previous value rather than going `UNDEF`; an
empty array yields 0. Reach for a channel-level `ha_entities()` composite only
when you need the list *contents* as Home Assistant attributes — which serves
Home Assistant only; `schema openhab` has no composite equivalent.

### Several instances of one app

Discovery ids derive from the app name: the discovery topic
`homeassistant/<component>/<app>/<object_id>/config`, `unique_id`
`cosalette_<app>_<object_id>`, and the device `identifiers` and `via_device`.
Two instances of the same app on one broker therefore claim the same
entities, even when their `MQTT__TOPIC_PREFIX` differs: the last one to
publish wins and Home Assistant shows only one instance.

Give each instance its own identity with `MQTT__INSTANCE_ID`
([ADR-089](../adr/ADR-089-opt-in-instance-identity-for-ha-discovery-and-openhab-output.md)):

```yaml
# docker-compose.yml
services:
  wiz-attic:
    environment:
      MQTT__TOPIC_PREFIX: house/attic/wiz
      MQTT__INSTANCE_ID: wiz_attic
  wiz-cellar:
    environment:
      MQTT__TOPIC_PREFIX: house/cellar/wiz
      MQTT__INSTANCE_ID: wiz_cellar
```

The instance id replaces the app name in every identity field: `node_id`,
`unique_id`, device `identifiers`, `via_device`, the bridge device name, and
the store key that discovery orphan cleanup uses, so one instance never
clears another's configs even when both share a store. In openHAB output it
names the Thing UID, Thing label, Item ids and item group. Topics still follow
`MQTT__TOPIC_PREFIX`, and the `origin` block still names the app. The
offline generators take the same value:

```bash
cosalette schema ha-discovery schema.yaml --instance-id wiz_attic
cosalette schema openhab schema.yaml --instance-id wiz_attic
```

`--instance-id` is rejected for a document that describes several apps.
Ids start with a lowercase letter and contain lowercase letters, digits, and
single underscores between nonempty segments (`[a-z][a-z0-9]*(?:_[a-z0-9]+)*`).
Uppercase, hyphens, leading digits, repeated underscores, and trailing underscores
are rejected instead of being normalized into another instance's identity.
OpenHAB Item and group prefixes preserve these underscores; unset ids retain
the existing CamelCase output.
Flat identities use a length-prefixed token, `i<length>_<id>` (for example
`i9_wiz_attic`), before appending device/entity segments. This keeps instance
`a` with device `b_sensor` distinct from instance `a_b` with device `sensor`.
The token appears in HA `unique_id`, bridge/device `identifiers`, `via_device`,
and openHAB Thing UIDs, channel links, Item ids and groups. Discovery topic
`node_id` and display labels still use the raw ID.

When the id is unset, output is byte-identical to earlier releases, so
existing entities keep their `unique_id`s. Setting it on a deployment that
is already discovered changes its ids once: Home Assistant creates new
entities, and the old retained configs stay until you delete the old device
in Home Assistant. With runtime discovery enabled, the app logs a warning at
startup when `MQTT__TOPIC_PREFIX` differs from the app name and no instance
id is set, because that is the usual sign of a second instance.

### OpenHAB Configuration

Generate OpenHAB `.things` and `.items` files:

```bash
cosalette schema openhab network.yaml --output both
cosalette schema openhab network.yaml --output things
cosalette schema openhab network.yaml --output items
```

Things use JSONPATH transformations to extract individual properties from JSON
payloads.  Items are typed according to `device_class` (e.g.
`Number:Temperature`) or explicit `x-cosalette-openhab.item_type` overrides.

Each resolved device produces **one** Thing (the union of its state and command
channels) rather than one Thing per channel, so a bidirectional device no longer
emits duplicate Thing UIDs.  Command channels and their Items carry a `_cmd`
suffix so they never collide with the state side, and both sides derive their
names from the same helper so an Item always links to the channel it names.
Command channels build an outbound JSON envelope with `formatBeforePublish`
(`{"<prop>":%s}`) instead of an inbound-only `transformationPattern`, and
boolean `switch` channels emit `on="true"` / `off="false"` so JSON booleans are
not left `UNDEF`.  Nested device addresses (`{app}/{room}/{device}/state`)
resolve the device to `{room}/{device}`.

#### OpenHAB availability

Every Thing carries a Thing-level config bracket wiring the openHAB MQTT
binding's availability support to the retained topic the runtime
`HealthReporter` already publishes (ADR-079):

```text
Thing mqtt:topic:broker:wiz2mqtt_desk "wiz2mqtt desk" (mqtt:broker:broker) [
    availabilityTopic="wiz2mqtt/desk/availability",
    payloadAvailable="online",
    payloadNotAvailable="offline"
] {
    Channels:
        ...
}
```

Named devices point at `{prefix}/{device}/availability`; an app with no named
devices points at `{prefix}/availability` — the same resolution the HA
generator uses. Unlike HA, the openHAB binding accepts a **single** topic, so
the app-level `{prefix}/status` LWT cannot be combined in: after an unclean
crash the retained availability topics stay at `"online"` and the Thing remains
ONLINE until the app restarts. This is a documented trade-off; operators who
prefer the crash-accurate signal over per-device granularity can override the
computed default with `thing_params`:

```python
openhab(
    thing_params={
        "availabilityTopic": "wiz2mqtt/status",
        "transformationPattern": "JSONPATH:$.status",
    }
)
```

`thing_params` is merged into the Thing bracket last. When several properties
of one Thing set it, they merge in channel-address then property-name order and
later entries win for the same key.

---

## Further Reading

- [ADR-033 — MQTT Schema Enforcement](../adr/ADR-033-mqtt-schema-enforcement.md) —
  decision record: format choice, distribution model, enforcement modes.
- [ADR-079 — OpenHAB Availability Wiring](../adr/ADR-079-openhab-availability-wiring-and-thing-level-override-passthrough.md) —
  Thing-level availability bracket, single-topic trade-off, `thing_params`.
- [Reference Network Schema](../assets/reference-network-schema.yaml) — annotated
  three-app fleet schema.
