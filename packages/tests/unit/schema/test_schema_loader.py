"""Unit tests for cosalette._schema._loader — Schema loading and parsing.

Test Techniques Used:
- Specification-based Testing: Verifying load pipeline contracts
- Equivalence Partitioning: Valid schemas, invalid versions, malformed YAML
- Error Guessing: Circular refs, missing keys, bad extensions
- Round-trip Testing: YAML → SchemaRegistry field verification
- Decision Table: _collect_properties variant kinds
  (flat, oneOf, anyOf, allOf, nested, empty, collision)
- Boundary Value Analysis: _extract_properties nested/array descent stops
  at one level
- Decision Table: require_optional over {jsonschema, yaml} x
  {installed, missing}
- Equivalence Partitioning: .json schema files parsed without PyYAML
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from cosalette._schema import HaEntitySpec, _loader
from cosalette._schema._loader import (
    FileSchemaSource,
    InlineSchemaSource,
    SchemaLoadError,
    load_schema,
)
from cosalette._schema._loader_helpers import (
    _build_ha_entity_specs,
    _collect_properties,
    _count_consumer_annotations,
    _extract_channels,
    _extract_properties,
)


@pytest.fixture
def schemas_dir() -> Path:
    return Path(__file__).parent.parent.parent / "fixtures" / "schemas"


class TestInlineSchemaSource:
    async def test_load_returns_content(self) -> None:
        source = InlineSchemaSource("test content")
        content = await source.load()
        assert content == "test content"

    def test_description(self) -> None:
        source = InlineSchemaSource("test")
        assert source.description == "<inline>"


class TestFileSchemaSource:
    async def test_load_reads_file(self, schemas_dir: Path) -> None:
        source = FileSchemaSource(schemas_dir / "valid_basic.yaml")
        content = await source.load()
        assert "asyncapi: 3.0.0" in content
        assert "vito2mqtt" in content

    async def test_load_nonexistent_raises(self) -> None:
        source = FileSchemaSource(Path("nonexistent.yaml"))
        with pytest.raises(FileNotFoundError):
            await source.load()


class TestRefResolution:
    async def test_internal_ref_resolved(self, schemas_dir: Path) -> None:
        source = FileSchemaSource(schemas_dir / "valid_with_refs.yaml")
        registry = await load_schema(source)

        # Verify $ref was resolved in payload schema
        temp_channel = registry.channels["temperatureState"]
        assert temp_channel.payload_schema is not None
        assert "$ref" not in str(temp_channel.payload_schema)
        assert temp_channel.payload_schema["type"] == "object"
        assert "temperature" in temp_channel.payload_schema["properties"]

    async def test_circular_ref_raises(self, schemas_dir: Path) -> None:
        source = FileSchemaSource(schemas_dir / "invalid_circular_ref.yaml")

        with pytest.raises(SchemaLoadError) as exc_info:
            await load_schema(source)

        assert "Circular reference" in str(exc_info.value)


class TestExtensionValidation:
    async def test_valid_extensions_pass(self, schemas_dir: Path) -> None:
        source = FileSchemaSource(schemas_dir / "valid_basic.yaml")
        # Should not raise
        await load_schema(source)

    async def test_invalid_enforcement_mode(self) -> None:
        yaml_content = """
asyncapi: 3.0.0
info:
  title: test
  version: 1.0.0
x-cosalette-enforcement:
  mode: invalid_mode
channels: {}
        """
        source = InlineSchemaSource(yaml_content.strip())

        with pytest.raises(SchemaLoadError) as exc_info:
            await load_schema(source)

        assert "mode must be" in str(exc_info.value)

    async def test_missing_requires_tag(self) -> None:
        yaml_content = """
asyncapi: 3.0.0
info:
  title: test
  version: 1.0.0
channels:
  test:
    address: test/topic
    x-cosalette-requires:
      - description: "missing tag field"
        """
        source = InlineSchemaSource(yaml_content.strip())

        with pytest.raises(SchemaLoadError) as exc_info:
            await load_schema(source)

        assert "must have 'tag' field" in str(exc_info.value)


class TestRequireOptional:
    """require_optional checks presence of one optional dependency.

    Technique: Decision Table — {jsonschema, yaml} x {installed, missing}.
    """

    def test_presence_check_does_not_import_dependencies(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Installed deps pass without being imported (memory footprint).

        Technique: Specification-based — the check must leave sys.modules
        unchanged so discovery does not keep jsonschema/yaml resident.
        """
        # Arrange
        for name in ("jsonschema", "yaml"):
            monkeypatch.delitem(sys.modules, name, raising=False)

        # Act
        for name in ("jsonschema", "yaml"):
            _loader.require_optional(name, "Feature")

        # Assert
        assert "jsonschema" not in sys.modules
        assert "yaml" not in sys.modules

    @pytest.mark.parametrize(
        ("missing", "package"), [("jsonschema", "jsonschema"), ("yaml", "pyyaml")]
    )
    def test_missing_dependency_raises_dependency_hint(
        self, monkeypatch: pytest.MonkeyPatch, missing: str, package: str
    ) -> None:
        """A missing dependency raises ImportError naming it and the extra."""
        # Arrange
        monkeypatch.setitem(sys.modules, missing, None)

        # Act / Assert
        with pytest.raises(
            ImportError,
            match=rf"^Feature requires {package}, .*\n\nHint: add {package} .*schema",
        ):
            _loader.require_optional(missing, "Feature")


class TestJsonSchemaFile:
    """A ``*.json`` schema file is parsed with cosalette._json, without PyYAML.

    Test Techniques Used:
        - Equivalence Partitioning: ``.json`` (any case) vs. other suffixes;
          valid JSON, malformed JSON, non-object JSON.
        - Round-trip Testing: a YAML fixture re-encoded as JSON loads to the
          same registry.
    """

    @pytest.mark.parametrize("suffix", [".json", ".JSON"])
    async def test_json_file_loads_without_pyyaml(
        self,
        schemas_dir: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        suffix: str,
    ) -> None:
        # Arrange
        expected = await load_schema(FileSchemaSource(schemas_dir / "valid_basic.yaml"))
        doc = yaml.safe_load((schemas_dir / "valid_basic.yaml").read_text())
        path = tmp_path / f"schema{suffix}"
        path.write_text(json.dumps(doc))
        monkeypatch.setitem(sys.modules, "yaml", None)

        # Act
        registry = await load_schema(FileSchemaSource(path))

        # Assert
        assert registry == expected

    async def test_yaml_file_still_requires_pyyaml(
        self, schemas_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Arrange
        monkeypatch.setitem(sys.modules, "yaml", None)

        # Act / Assert
        with pytest.raises(
            ImportError, match=r"^A YAML schema requires pyyaml, which is not installed"
        ):
            await load_schema(FileSchemaSource(schemas_dir / "valid_basic.yaml"))

    @pytest.mark.parametrize(
        ("content", "message"),
        [
            ("{not json", "Failed to parse JSON"),
            ("[1, 2]", "must be a JSON mapping, got: list"),
        ],
        ids=["malformed", "array"],
    )
    async def test_invalid_json_raises_load_error(
        self, tmp_path: Path, content: str, message: str
    ) -> None:
        # Arrange
        path = tmp_path / "schema.json"
        path.write_text(content)

        # Act / Assert
        with pytest.raises(SchemaLoadError, match=message):
            await load_schema(FileSchemaSource(path))


class TestLoadSchema:
    async def test_load_basic_per_app_schema(self, schemas_dir: Path) -> None:
        source = FileSchemaSource(schemas_dir / "valid_basic.yaml")
        registry = await load_schema(source)

        assert registry.app_name == "vito2mqtt"
        assert registry.app_version == "0.2.0"
        assert registry.asyncapi_version == "3.0.0"
        assert registry.enforcement.mode == "warn"
        assert "temperatureState" in registry.channels
        assert "publishTemperature" in registry.operations

        # Verify operation links to channel
        op = registry.operations["publishTemperature"]
        assert op.channel_ref == "temperatureState"
        assert op.archetype == "telemetry"

    async def test_load_schema_with_refs(self, schemas_dir: Path) -> None:
        source = FileSchemaSource(schemas_dir / "valid_with_refs.yaml")
        registry = await load_schema(source)

        # Verify component schemas are preserved
        assert "TemperaturePayload" in registry.component_schemas

        # Verify $ref was resolved in channel payload
        temp_channel = registry.channels["temperatureState"]
        payload = temp_channel.payload_schema
        assert payload is not None
        assert payload["type"] == "object"
        assert "temperature" in payload["properties"]
        assert "unit" in payload["properties"]

    async def test_load_network_schema(self, schemas_dir: Path) -> None:
        source = FileSchemaSource(schemas_dir / "network_basic.yaml")
        registry = await load_schema(source)

        # Network schema should have app_name=None due to network_level=True
        assert registry.app_name is None
        assert registry.enforcement.network_level is True
        assert registry.enforcement.mode == "strict"

        # Should include channels from both apps + shared
        assert "vitoTemperature" in registry.channels
        assert "airthingsAirQuality" in registry.channels
        assert "appStatus" in registry.channels

        # Verify app-specific channels have correct app_name
        vito_channel = registry.channels["vitoTemperature"]
        assert vito_channel.app_name == "vito2mqtt"

        airthings_channel = registry.channels["airthingsAirQuality"]
        assert airthings_channel.app_name == "airthings2mqtt"

        # Verify shared channel has scope
        status_channel = registry.channels["appStatus"]
        assert status_channel.scope == "all_apps"

    async def test_load_invalid_version(self, schemas_dir: Path) -> None:
        source = FileSchemaSource(schemas_dir / "invalid_version.yaml")

        with pytest.raises(SchemaLoadError) as exc_info:
            await load_schema(source)

        assert "Unsupported AsyncAPI version" in str(exc_info.value)

    async def test_load_invalid_yaml(self) -> None:
        malformed_yaml = "{ invalid: yaml: content }"
        source = InlineSchemaSource(malformed_yaml)

        with pytest.raises(SchemaLoadError) as exc_info:
            await load_schema(source)

        assert "Failed to parse YAML" in str(exc_info.value)

    @pytest.mark.parametrize(
        ("yaml_input", "description"),
        [
            ("", "empty document (None)"),
            ("- item1\n- item2", "list instead of mapping"),
            ("42", "scalar integer"),
            ('"just a string"', "scalar string"),
        ],
    )
    async def test_load_non_dict_yaml_raises(
        self, yaml_input: str, description: str
    ) -> None:
        source = InlineSchemaSource(yaml_input)

        with pytest.raises(SchemaLoadError) as exc_info:
            await load_schema(source)

        assert "must be a YAML mapping" in str(exc_info.value), description

    async def test_load_consumer_metadata_extracted(self, schemas_dir: Path) -> None:
        source = FileSchemaSource(schemas_dir / "network_basic.yaml")
        registry = await load_schema(source)

        # Check vito temperature channel has consumer metadata
        vito_channel = registry.channels["vitoTemperature"]
        assert "temperature" in vito_channel.properties

        temp_prop = vito_channel.properties["temperature"]
        assert temp_prop.consumer is not None
        assert temp_prop.consumer.device_class == "temperature"
        assert temp_prop.consumer.unit == "°C"
        assert temp_prop.consumer.display_name == "Heating Water Temperature"
        assert temp_prop.consumer.state_class == "measurement"

        # Check airthings channel has multiple properties with metadata
        air_channel = registry.channels["airthingsAirQuality"]
        assert "co2" in air_channel.properties

        co2_prop = air_channel.properties["co2"]
        assert co2_prop.consumer is not None
        assert co2_prop.consumer.device_class == "carbon_dioxide"
        assert co2_prop.consumer.unit == "ppm"
        assert co2_prop.consumer.display_name == "CO₂"

    async def test_load_operations_linked(self, schemas_dir: Path) -> None:
        source = FileSchemaSource(schemas_dir / "network_basic.yaml")
        registry = await load_schema(source)

        # Verify operations properly link to channels
        pub_vito_op = registry.operations["publishVitoTemperature"]
        assert pub_vito_op.action == "send"
        assert pub_vito_op.channel_ref == "vitoTemperature"

        recv_vito_op = registry.operations["receiveVitoValveCommand"]
        assert recv_vito_op.action == "receive"
        assert recv_vito_op.channel_ref == "vitoValveCommand"

        # Verify channel directions were inferred from operations
        vito_temp_channel = registry.channels["vitoTemperature"]
        assert vito_temp_channel.direction == "send"

        vito_valve_channel = registry.channels["vitoValveCommand"]
        assert vito_valve_channel.direction == "receive"

    async def test_stream_archetype_loads_successfully(self) -> None:
        """x-cosalette-archetype: stream round-trips through the loader."""
        yaml_content = """
asyncapi: 3.0.0
info:
  title: test
  version: 1.0.0
channels:
  readingsState:
    address: myapp/readings/state
    x-cosalette-archetype: stream
    messages:
      message:
        payload:
          type: object
operations:
  publishReadingsState:
    action: send
    channel:
      $ref: "#/channels/readingsState"
    x-cosalette-archetype: stream
""".strip()
        source = InlineSchemaSource(yaml_content)
        registry = await load_schema(source)

        channel = registry.channels["readingsState"]
        assert channel.archetype == "stream"
        op = registry.operations["publishReadingsState"]
        assert op.archetype == "stream"

    async def test_unknown_archetype_raises_schema_load_error(self) -> None:
        """An unknown x-cosalette-archetype value raises SchemaLoadError."""
        yaml_content = """
asyncapi: 3.0.0
info:
  title: test
  version: 1.0.0
channels:
  bogusChannel:
    address: myapp/bogus/state
    x-cosalette-archetype: bogus
""".strip()
        source = InlineSchemaSource(yaml_content)

        with pytest.raises(SchemaLoadError) as exc_info:
            await load_schema(source)

        assert "bogus" in str(exc_info.value)  # rejected value named in error
        assert "stream" in str(exc_info.value)  # valid set listed in error

    async def test_discoverable_false_round_trips(self) -> None:
        """x-cosalette-discoverable: false parses into ChannelSchema (ADR-073)."""
        yaml_content = """
asyncapi: 3.0.0
info:
  title: test
  version: 1.0.0
channels:
  hiddenState:
    address: myapp/hidden/state
    x-cosalette-archetype: telemetry
    x-cosalette-discoverable: false
    messages:
      message:
        payload:
          type: object
""".strip()
        source = InlineSchemaSource(yaml_content)
        registry = await load_schema(source)

        assert registry.channels["hiddenState"].discoverable is False

    async def test_discoverable_defaults_true_when_absent(self) -> None:
        """A document without the key keeps the pre-ADR-073 default (True)."""
        yaml_content = """
asyncapi: 3.0.0
info:
  title: test
  version: 1.0.0
channels:
  visibleState:
    address: myapp/visible/state
    x-cosalette-archetype: telemetry
    messages:
      message:
        payload:
          type: object
""".strip()
        source = InlineSchemaSource(yaml_content)
        registry = await load_schema(source)

        assert registry.channels["visibleState"].discoverable is True

    async def test_non_bool_discoverable_raises_schema_load_error(self) -> None:
        """A non-boolean x-cosalette-discoverable is rejected fail-loud."""
        yaml_content = """
asyncapi: 3.0.0
info:
  title: test
  version: 1.0.0
channels:
  hiddenState:
    address: myapp/hidden/state
    x-cosalette-archetype: telemetry
    x-cosalette-discoverable: nope
    messages:
      message:
        payload:
          type: object
""".strip()
        source = InlineSchemaSource(yaml_content)

        with pytest.raises(SchemaLoadError) as exc_info:
            await load_schema(source)

        assert "discoverable" in str(exc_info.value)

    async def test_explicit_null_discoverable_raises_schema_load_error(self) -> None:
        """An explicit null opt-out is rejected, not silently defaulted to True."""
        yaml_content = """
asyncapi: 3.0.0
info:
  title: test
  version: 1.0.0
channels:
  hiddenState:
    address: myapp/hidden/state
    x-cosalette-archetype: telemetry
    x-cosalette-discoverable: null
    messages:
      message:
        payload:
          type: object
""".strip()
        source = InlineSchemaSource(yaml_content)

        with pytest.raises(SchemaLoadError) as exc_info:
            await load_schema(source)

        assert "discoverable" in str(exc_info.value)


class TestCollectProperties:
    """Unit tests for the _collect_properties recursive helper.

    Test Techniques Used:
    - Decision Table: each composition keyword (oneOf/anyOf/allOf) and the
      co-presence of direct properties are independent conditions;
      empty/None are boundary cases.
    - Equivalence Partitioning: flat-object, union-only, mixed
      (properties + composition), empty/None.
    - Error Guessing: name collisions, nested composition, non-object
      variants, empty top-level properties alongside composition.
    """

    def test_flat_object_fast_path(self) -> None:
        """Flat object payload returns its properties directly."""
        schema = {"type": "object", "properties": {"temp": {"type": "number"}}}
        result = _collect_properties(schema)
        assert list(result) == ["temp"]
        assert result["temp"] == {"type": "number"}

    def test_none_returns_empty(self) -> None:
        """None input returns empty dict."""
        assert _collect_properties(None) == {}

    def test_empty_dict_returns_empty(self) -> None:
        """Empty dict (falsy) returns empty dict."""
        assert _collect_properties({}) == {}

    def test_oneof_typed_plus_null_variant(self) -> None:
        """oneOf with typed + null-ish variant exposes typed properties."""
        schema = {
            "oneOf": [
                {
                    "type": "object",
                    "properties": {
                        "temperature": {"type": "number"},
                        "unit": {"type": "string"},
                    },
                },
                {"type": "null"},  # no properties — contributes nothing
            ]
        }
        result = _collect_properties(schema)
        assert set(result) == {"temperature", "unit"}

    def test_anyof_merges_properties(self) -> None:
        """anyOf merges all variant properties."""
        schema = {
            "anyOf": [
                {"type": "object", "properties": {"a": {"type": "string"}}},
                {"type": "object", "properties": {"b": {"type": "integer"}}},
            ]
        }
        result = _collect_properties(schema)
        assert set(result) == {"a", "b"}

    def test_allof_merges_properties(self) -> None:
        """allOf merges all variant properties."""
        schema = {
            "allOf": [
                {"type": "object", "properties": {"x": {"type": "number"}}},
                {"type": "object", "properties": {"y": {"type": "boolean"}}},
            ]
        }
        result = _collect_properties(schema)
        assert set(result) == {"x", "y"}

    def test_nested_composition_oneof_containing_anyof(self) -> None:
        """Nested: oneOf[typed_model, anyOf[dict, null]] — the vito pattern."""
        # Mirrors real `schema init` output for telemetry+command shared channels.
        schema = {
            "oneOf": [
                {
                    "type": "object",
                    "properties": {"flow_temp": {"type": "number"}},
                },
                {
                    "anyOf": [
                        {"type": "object", "additionalProperties": True},
                        {"type": "null"},
                    ]
                },
            ]
        }
        result = _collect_properties(schema)
        # Only the typed variant contributes; the anyOf variants have no properties.
        assert set(result) == {"flow_temp"}

    def test_first_writer_wins_on_collision(self) -> None:
        """When two variants declare the same property name, the first schema wins."""
        typed_schema = {"type": "string", "title": "TypedString"}
        loose_schema = {"type": "string"}  # looser — no title
        schema = {
            "oneOf": [
                {"type": "object", "properties": {"value": typed_schema}},
                {"type": "object", "properties": {"value": loose_schema}},
            ]
        }
        result = _collect_properties(schema)
        # First variant wins.
        assert result["value"] == typed_schema

    def test_no_properties_anywhere_returns_empty(self) -> None:
        """Composition with no variant carrying properties yields empty dict."""
        schema = {
            "oneOf": [
                {"type": "null"},
                {"type": "object", "additionalProperties": True},
            ]
        }
        assert _collect_properties(schema) == {}

    def test_properties_and_oneof_at_same_level_merges_both(self) -> None:
        """Direct properties + oneOf at the same level — both are collected.

        Technique: Error Guessing — an early-return on 'properties in schema'
        would silently drop the oneOf variants; this test guards against it.
        """
        schema = {
            "properties": {"base": {"type": "string"}},
            "oneOf": [{"type": "object", "properties": {"extra": {"type": "number"}}}],
        }
        result = _collect_properties(schema)
        assert set(result) == {"base", "extra"}

    def test_empty_properties_and_oneof_still_traverses_variants(self) -> None:
        """properties: {} plus oneOf — variants must still be traversed.

        Technique: Boundary Value Analysis — empty direct-properties map
        is the corner-case that silently returned {} before the fix.
        """
        schema = {
            "properties": {},
            "oneOf": [{"type": "object", "properties": {"value": {"type": "integer"}}}],
        }
        result = _collect_properties(schema)
        assert set(result) == {"value"}

    def test_direct_properties_take_precedence_over_variant_on_collision(self) -> None:
        """Direct properties win over same-named variant properties (first-writer).

        Technique: Decision Table — collision between direct-level and
        composition-level properties.
        """
        schema = {
            "properties": {"x": {"type": "string", "title": "Direct"}},
            "allOf": [{"properties": {"x": {"type": "integer", "title": "Variant"}}}],
        }
        result = _collect_properties(schema)
        assert result["x"]["title"] == "Direct"

    def test_allof_flat_and_sub_composition(self) -> None:
        """allOf with a flat variant and a nested anyOf variant.

        Technique: Error Guessing — allOf containing sub-composition
        (mirrors the command-echo anyOf nesting for a different keyword).
        """
        schema = {
            "allOf": [
                {"type": "object", "properties": {"x": {"type": "number"}}},
                {
                    "anyOf": [
                        {"type": "object", "additionalProperties": True},
                        {"type": "null"},
                    ]
                },
            ]
        }
        result = _collect_properties(schema)
        assert set(result) == {"x"}


class TestExtractPropertiesUnionPayload:
    """_extract_properties descends into oneOf/anyOf/allOf for full
    PropertySchema output.

    Test Techniques Used:
    - Specification-based: confirms x-cosalette-consumer metadata is reachable
      through oneOf/anyOf/allOf composition keywords.
    - Equivalence Partitioning: None / flat-object / oneOf / anyOf / allOf
      union-payload input classes.
    - Boundary Value Analysis: empty dict yields empty result.
    - Equivalence Partitioning: flat-object and oneOf/anyOf/allOf variants
      produce consistent output; consumer annotations inside oneOf[0] variants
      are surfaced via union-payload traversal.
    """

    def test_flat_object_unchanged(self) -> None:
        """Flat-object payload produces PropertySchema exactly as before."""
        schema = {
            "type": "object",
            "properties": {
                "temp": {
                    "type": "number",
                    "x-cosalette-consumer": {
                        "display_name": "Temperature",
                        "device_class": "temperature",
                        "unit": "°C",
                        "state_class": "measurement",
                    },
                }
            },
        }
        result = _extract_properties(schema)
        assert "temp" in result
        assert result["temp"].consumer is not None
        assert result["temp"].consumer.device_class == "temperature"

    def test_oneof_consumer_metadata_reachable(self) -> None:
        """x-cosalette-consumer inside a oneOf variant is extracted into PropertySchema.

        Consumer annotations nested under oneOf[0].properties
        are extracted via union-payload traversal.
        """
        schema = {
            "oneOf": [
                {
                    "type": "object",
                    "properties": {
                        "hot_water_temperature": {
                            "type": "number",
                            "x-cosalette-consumer": {
                                "display_name": "Hot Water Temperature",
                                "device_class": "temperature",
                                "unit": "\u00b0C",
                                "state_class": "measurement",
                            },
                        }
                    },
                },
                {
                    "anyOf": [
                        {"type": "object", "additionalProperties": True},
                        {"type": "null"},
                    ]
                },
            ]
        }
        result = _extract_properties(schema)
        assert "hot_water_temperature" in result, (
            "Property inside oneOf[0] must be reachable by _extract_properties"
        )
        prop = result["hot_water_temperature"]
        assert prop.consumer is not None
        assert prop.consumer.display_name == "Hot Water Temperature"
        assert prop.consumer.device_class == "temperature"
        assert prop.consumer.unit == "\u00b0C"
        assert prop.consumer.state_class == "measurement"

    def test_anyof_consumer_metadata_reachable(self) -> None:
        """x-cosalette-consumer inside an anyOf variant is extracted."""
        schema = {
            "anyOf": [
                {
                    "type": "object",
                    "properties": {
                        "flow_temperature": {
                            "type": "number",
                            "x-cosalette-consumer": {
                                "display_name": "Flow Temperature",
                                "device_class": "temperature",
                                "unit": "\u00b0C",
                                "state_class": "measurement",
                            },
                        }
                    },
                },
                {"type": "null"},
            ]
        }
        result = _extract_properties(schema)
        assert "flow_temperature" in result
        prop = result["flow_temperature"]
        assert prop.consumer is not None
        assert prop.consumer.device_class == "temperature"

    def test_allof_consumer_metadata_reachable(self) -> None:
        """x-cosalette-consumer inside an allOf variant is extracted."""
        schema = {
            "allOf": [
                {
                    "type": "object",
                    "properties": {
                        "pump_speed": {
                            "type": "integer",
                            "x-cosalette-consumer": {
                                "display_name": "Pump Speed",
                                "device_class": "power_factor",
                                "unit": "%",
                                "state_class": "measurement",
                            },
                        }
                    },
                }
            ]
        }
        result = _extract_properties(schema)
        assert "pump_speed" in result
        prop = result["pump_speed"]
        assert prop.consumer is not None
        assert prop.consumer.display_name == "Pump Speed"

    def test_none_payload_returns_empty(self) -> None:
        """None payload_schema produces no PropertySchema objects."""
        assert _extract_properties(None) == {}

    def test_empty_dict_returns_empty(self) -> None:
        """Empty dict payload produces no PropertySchema objects.

        Technique: Boundary Value Analysis — empty schema at the function
        boundary confirms the not-schema guard propagates correctly.
        """
        assert _extract_properties({}) == {}


class TestExtractPropertiesNestedDescent:
    """_extract_properties descends one level into array items and nested
    object properties.

    Test Techniques Used:
    - Specification-based: verifies the caldates2mqtt regression — a
      consumer annotation on an array item's property is reachable as
      ``events[].title``.
    - Equivalence Partitioning: array-of-objects, nested object, scalar
      array items (no descent), and collision-handling input classes.
    - Boundary Value Analysis: descent stops at one level.
    """

    def test_array_item_consumer_reachable_as_bracket_name(self) -> None:
        """A consumer annotation on an array item's property is reachable
        under ``{name}[].{sub}`` — the shipped caldates2mqtt case."""
        schema = {
            "type": "object",
            "properties": {
                "events": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {
                                "type": "string",
                                "x-cosalette-consumer": {"display_name": "Title"},
                            },
                            "date": {
                                "type": "string",
                                "x-cosalette-consumer": {"display_name": "Date"},
                            },
                        },
                    },
                }
            },
        }
        result = _extract_properties(schema)
        assert "events" in result
        assert result["events"].consumer is None
        assert "events[].title" in result
        title_consumer = result["events[].title"].consumer
        assert title_consumer is not None
        assert title_consumer.display_name == "Title"
        assert "events[].date" in result
        date_consumer = result["events[].date"].consumer
        assert date_consumer is not None
        assert date_consumer.display_name == "Date"

    def test_nested_object_consumer_reachable_as_dotted_name(self) -> None:
        """A consumer annotation on a plain (non-array) nested object
        property is reachable under ``{name}.{sub}``."""
        schema = {
            "type": "object",
            "properties": {
                "location": {
                    "type": "object",
                    "properties": {
                        "lat": {
                            "type": "number",
                            "x-cosalette-consumer": {"display_name": "Latitude"},
                        }
                    },
                }
            },
        }
        result = _extract_properties(schema)
        assert "location.lat" in result
        lat_consumer = result["location.lat"].consumer
        assert lat_consumer is not None
        assert lat_consumer.display_name == "Latitude"

    def test_scalar_array_items_are_not_descended(self) -> None:
        """An array of scalar items contributes no child entries.

        Note: ``items: {type: string}`` is a dict, so this exercises the
        ``if isinstance(items_schema, dict)`` branch; ``_collect_properties``
        on a schema with no ``properties``/composition keys returns ``{}``.
        """
        schema = {
            "type": "object",
            "properties": {"tags": {"type": "array", "items": {"type": "string"}}},
        }
        result = _extract_properties(schema)
        assert set(result) == {"tags"}

    def test_array_without_items_produces_no_children(self) -> None:
        """An array with no ``items`` key produces no child entries
        (else-branch with no composition keys on the array schema)."""
        schema = {
            "type": "object",
            "properties": {"tags": {"type": "array"}},
        }
        result = _extract_properties(schema)
        assert set(result) == {"tags"}

    def test_tuple_form_items_produces_no_children(self) -> None:
        """Tuple-form ``items`` (a list) is not descended."""
        schema = {
            "type": "object",
            "properties": {
                "pair": {
                    "type": "array",
                    "items": [{"type": "string"}, {"type": "number"}],
                }
            },
        }
        result = _extract_properties(schema)
        assert set(result) == {"pair"}

    def test_only_one_level_is_descended(self) -> None:
        """A second level of nesting (object inside an array item's object
        property) is not flattened — descent is intentionally limited to one
        level to avoid unbounded recursion on deeply nested schemas.
        """
        schema = {
            "type": "object",
            "properties": {
                "events": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "location": {
                                "type": "object",
                                "properties": {
                                    "lat": {
                                        "type": "number",
                                        "x-cosalette-consumer": {
                                            "display_name": "Latitude"
                                        },
                                    }
                                },
                            }
                        },
                    },
                }
            },
        }
        result = _extract_properties(schema)
        assert "events[].location" in result
        assert "events[].location.lat" not in result

    def test_flattened_name_does_not_override_existing_direct_property(
        self,
    ) -> None:
        """A direct top-level property wins over a same-named flattened
        entry, regardless of definition order in the schema.
        """
        schema = {
            "type": "object",
            "properties": {
                "events[].title": {"type": "string", "title": "Direct"},
                "events": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "title": "Nested"},
                        },
                    },
                },
            },
        }
        result = _extract_properties(schema)
        assert result["events[].title"].json_schema["title"] == "Direct"

    def test_direct_property_wins_over_flattened_regardless_of_order(
        self,
    ) -> None:
        """A direct top-level property wins even when defined *after* the
        array property that would generate the same flattened child name."""
        schema = {
            "type": "object",
            "properties": {
                "events": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "title": "Nested"},
                        },
                    },
                },
                "events[].title": {"type": "string", "title": "Direct"},
            },
        }
        result = _extract_properties(schema)
        assert result["events[].title"].json_schema["title"] == "Direct"

    def test_array_items_with_composition_are_descended(self) -> None:
        """Items using oneOf/anyOf delegate to _collect_properties, making
        consumer annotations on variant properties reachable."""
        schema = {
            "type": "object",
            "properties": {
                "events": {
                    "type": "array",
                    "items": {
                        "oneOf": [
                            {
                                "type": "object",
                                "properties": {
                                    "title": {
                                        "type": "string",
                                        "x-cosalette-consumer": {
                                            "display_name": "Title"
                                        },
                                    }
                                },
                            },
                            {"type": "null"},
                        ]
                    },
                }
            },
        }
        result = _extract_properties(schema)
        assert "events[].title" in result
        title_consumer = result["events[].title"].consumer
        assert title_consumer is not None
        assert title_consumer.display_name == "Title"

    def test_nested_object_via_composition_is_descended(self) -> None:
        """A nullable nested object (wrapped in oneOf) contributes dotted
        child entries via the else-branch _collect_properties delegation."""
        schema = {
            "type": "object",
            "properties": {
                "location": {
                    "oneOf": [
                        {
                            "type": "object",
                            "properties": {
                                "lat": {
                                    "type": "number",
                                    "x-cosalette-consumer": {
                                        "display_name": "Latitude"
                                    },
                                }
                            },
                        },
                        {"type": "null"},
                    ]
                }
            },
        }
        result = _extract_properties(schema)
        assert "location.lat" in result
        lat_consumer = result["location.lat"].consumer
        assert lat_consumer is not None
        assert lat_consumer.display_name == "Latitude"


class TestFilterForAppIntegration:
    async def test_filter_vito2mqtt_from_network(self, schemas_dir: Path) -> None:
        source = FileSchemaSource(schemas_dir / "network_basic.yaml")
        registry = await load_schema(source)

        vito_registry = registry.filter_for_app("vito2mqtt")

        # Should include vito channels + shared appStatus
        assert "vitoTemperature" in vito_registry.channels
        assert "vitoValveCommand" in vito_registry.channels
        assert "appStatus" in vito_registry.channels  # scope="all_apps"

        # Should NOT include airthings channels
        assert "airthingsAirQuality" not in vito_registry.channels

        # Should filter operations
        assert "publishVitoTemperature" in vito_registry.operations
        assert "receiveVitoValveCommand" in vito_registry.operations
        assert "publishAirthingsAirQuality" not in vito_registry.operations

    async def test_filter_airthings_from_network(self, schemas_dir: Path) -> None:
        source = FileSchemaSource(schemas_dir / "network_basic.yaml")
        registry = await load_schema(source)

        airthings_registry = registry.filter_for_app("airthings2mqtt")

        # Should include airthings channels + shared appStatus
        assert "airthingsAirQuality" in airthings_registry.channels
        assert "appStatus" in airthings_registry.channels  # scope="all_apps"

        # Should NOT include vito channels
        assert "vitoTemperature" not in airthings_registry.channels
        assert "vitoValveCommand" not in airthings_registry.channels

        # Should filter operations
        assert "publishAirthingsAirQuality" in airthings_registry.operations
        assert "publishVitoTemperature" not in airthings_registry.operations

    async def test_filter_unknown_app(self, schemas_dir: Path) -> None:
        source = FileSchemaSource(schemas_dir / "network_basic.yaml")
        registry = await load_schema(source)

        unknown_registry = registry.filter_for_app("unknown_app")

        # Should only include shared channels (scope="all_apps")
        assert "appStatus" in unknown_registry.channels
        assert "vitoTemperature" not in unknown_registry.channels
        assert "airthingsAirQuality" not in unknown_registry.channels

        # No operations should remain since no matching channels
        assert len(unknown_registry.operations) == 0


class TestBuildHaEntitySpecs:
    """_build_ha_entity_specs reads channel-level composite entities (ADR-057)."""

    def test_none_payload_returns_empty(self) -> None:
        assert _build_ha_entity_specs(None) == ()

    def test_no_extension_key_returns_empty(self) -> None:
        assert _build_ha_entity_specs({"type": "object", "properties": {}}) == ()

    def test_non_dict_extension_value_returns_empty(self) -> None:
        assert _build_ha_entity_specs({"x-cosalette-ha-discovery": "oops"}) == ()

    def test_missing_entities_key_returns_empty(self) -> None:
        assert _build_ha_entity_specs({"x-cosalette-ha-discovery": {}}) == ()

    def test_non_list_entities_returns_empty(self) -> None:
        schema = {"x-cosalette-ha-discovery": {"entities": "oops"}}
        assert _build_ha_entity_specs(schema) == ()

    def test_entry_missing_component_is_skipped(self) -> None:
        schema = {"x-cosalette-ha-discovery": {"entities": [{"name": "Desk Lamp"}]}}
        assert _build_ha_entity_specs(schema) == ()

    def test_non_dict_entry_is_skipped(self) -> None:
        schema = {"x-cosalette-ha-discovery": {"entities": ["oops"]}}
        assert _build_ha_entity_specs(schema) == ()

    def test_multiple_entities_build_in_order(self) -> None:
        schema = {
            "x-cosalette-ha-discovery": {
                "entities": [
                    {"component": "light", "name": "Desk Lamp"},
                    {"component": "sensor", "extra": {"unit_of_measurement": "lx"}},
                ]
            }
        }
        assert _build_ha_entity_specs(schema) == (
            HaEntitySpec(component="light", name="Desk Lamp"),
            HaEntitySpec(component="sensor", extra={"unit_of_measurement": "lx"}),
        )

    def test_null_extra_treated_as_absent(self) -> None:
        schema = {
            "x-cosalette-ha-discovery": {
                "entities": [{"component": "light", "extra": None}]
            }
        }
        assert _build_ha_entity_specs(schema) == (HaEntitySpec(component="light"),)

    def test_non_string_name_is_coerced_to_none(self) -> None:
        """A numeric or non-string name must not flow into HaEntitySpec.name."""
        schema = {
            "x-cosalette-ha-discovery": {
                "entities": [{"component": "light", "name": 42}]
            }
        }
        assert _build_ha_entity_specs(schema) == (HaEntitySpec(component="light"),)

    def test_whitespace_only_component_is_skipped(self) -> None:
        schema = {"x-cosalette-ha-discovery": {"entities": [{"component": "   "}]}}
        assert _build_ha_entity_specs(schema) == ()

    def test_component_with_mqtt_wildcard_chars_is_skipped(self) -> None:
        """Component with MQTT-illegal characters must be rejected at load time."""
        for bad in ("light/+", "sen#sor", "co+mponent", "bad component"):
            schema = {"x-cosalette-ha-discovery": {"entities": [{"component": bad}]}}
            assert _build_ha_entity_specs(schema) == (), f"expected skip for {bad!r}"


class TestExtractChannelsHaEntities:
    """_extract_channels wires ha_entities onto ChannelSchema (ADR-057)."""

    def test_channel_without_entities_gets_empty_tuple(self) -> None:
        doc = {
            "channels": {
                "bulbState": {
                    "address": "wiz2mqtt/bedside/state",
                    "messages": {
                        "message": {
                            "payload": {"type": "object", "properties": {}},
                        }
                    },
                }
            }
        }
        channels = _extract_channels(doc)
        assert channels["bulbState"].ha_entities == ()

    def test_channel_with_composite_entity_populates_ha_entities(self) -> None:
        doc = {
            "channels": {
                "bulbState": {
                    "address": "wiz2mqtt/bedside/state",
                    "messages": {
                        "message": {
                            "payload": {
                                "type": "object",
                                "properties": {},
                                "x-cosalette-ha-discovery": {
                                    "entities": [
                                        {
                                            "component": "light",
                                            "name": "Bedside Lamp",
                                            "extra": {"schema": "json"},
                                        }
                                    ]
                                },
                            },
                        }
                    },
                }
            }
        }
        channels = _extract_channels(doc)
        assert channels["bulbState"].ha_entities == (
            HaEntitySpec(
                component="light", name="Bedside Lamp", extra={"schema": "json"}
            ),
        )


# ---------------------------------------------------------------------------
# F23 — "annotations found in unreachable positions" diagnostic
# ---------------------------------------------------------------------------


class TestCountConsumerAnnotations:
    """_count_consumer_annotations — unrestricted-depth counter for F23.

    Test Techniques Used:
    - Boundary Value Analysis: no depth limit, unlike _collect_properties.
    - Equivalence Partitioning: dict/list/scalar node kinds.
    - Specification-based: an empty x-cosalette-consumer block does not count
      (mirrors _build_property_schema treating it as absent).
    """

    def test_none_and_scalars_count_zero(self) -> None:
        assert _count_consumer_annotations(None) == 0
        assert _count_consumer_annotations("string") == 0
        assert _count_consumer_annotations(42) == 0

    def test_top_level_block_counts_one(self) -> None:
        schema = {"type": "number", "x-cosalette-consumer": {"display_name": "T"}}
        assert _count_consumer_annotations(schema) == 1

    def test_empty_consumer_block_does_not_count(self) -> None:
        schema = {"type": "number", "x-cosalette-consumer": {}}
        assert _count_consumer_annotations(schema) == 0

    def test_finds_annotations_nested_arbitrarily_deep(self) -> None:
        """Two levels of array+object nesting — beyond the loader's one-level
        descent — is still found by the unrestricted counter."""
        schema = {
            "type": "object",
            "properties": {
                "readings": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "meta": {
                                "type": "object",
                                "properties": {
                                    "label": {
                                        "type": "string",
                                        "x-cosalette-consumer": {
                                            "display_name": "Label"
                                        },
                                    }
                                },
                            }
                        },
                    },
                }
            },
        }
        assert _count_consumer_annotations(schema) == 1

    def test_sums_multiple_annotations_across_dict_and_list(self) -> None:
        schema = {
            "properties": {
                "a": {"x-cosalette-consumer": {"display_name": "A"}},
                "b": {"x-cosalette-consumer": {"display_name": "B"}},
            },
            "oneOf": [{"x-cosalette-consumer": {"display_name": "C"}}],
        }
        assert _count_consumer_annotations(schema) == 3


class TestUnreachableConsumerChannels:
    """load_schema() flags channels with unreachable consumer() blocks (F23)."""

    async def test_reachable_only_yields_empty_set(self) -> None:
        doc = """
asyncapi: 3.0.0
info: {title: probe, version: 1.0.0}
channels:
  sensorState:
    address: probe/sensor/state
    x-cosalette-app: probe
    x-cosalette-archetype: telemetry
    messages:
      reading:
        payload:
          type: object
          properties:
            temperature:
              type: number
              x-cosalette-consumer: {display_name: Temperature}
"""
        registry = await load_schema(InlineSchemaSource(doc))
        assert registry.unreachable_consumer_channels == frozenset()

    async def test_deeply_nested_annotation_is_flagged_unreachable(self) -> None:
        doc = """
asyncapi: 3.0.0
info: {title: probe, version: 1.0.0}
channels:
  sensorState:
    address: probe/sensor/state
    x-cosalette-app: probe
    x-cosalette-archetype: telemetry
    messages:
      reading:
        payload:
          type: object
          properties:
            readings:
              type: array
              items:
                type: object
                properties:
                  meta:
                    type: object
                    properties:
                      label:
                        type: string
                        x-cosalette-consumer: {display_name: Label}
"""
        registry = await load_schema(InlineSchemaSource(doc))
        assert registry.unreachable_consumer_channels == frozenset({"sensorState"})
        # And the annotation genuinely produced no PropertySchema.consumer.
        channel = registry.channels["sensorState"]
        assert all(p.consumer is None for p in channel.properties.values())

    async def test_filter_for_app_intersects_unreachable_set(self) -> None:
        """filter_for_app narrows unreachable_consumer_channels to the filtered set."""
        doc = """
asyncapi: 3.0.0
info: {title: probe, version: 1.0.0}
x-cosalette-enforcement: {network_level: true}
channels:
  probeState:
    address: probe/sensor/state
    x-cosalette-app: probe
    x-cosalette-archetype: telemetry
    messages:
      reading:
        payload:
          type: object
          properties:
            readings:
              type: array
              items:
                type: object
                properties:
                  meta:
                    type: object
                    properties:
                      label:
                        type: string
                        x-cosalette-consumer: {display_name: Label}
  otherAppState:
    address: other/sensor/state
    x-cosalette-app: other
    x-cosalette-archetype: telemetry
    messages:
      reading:
        payload: {type: object, properties: {}}
"""
        registry = await load_schema(InlineSchemaSource(doc))
        assert registry.unreachable_consumer_channels == frozenset({"probeState"})

        filtered = registry.filter_for_app("other")
        assert filtered.unreachable_consumer_channels == frozenset()

        same_app = registry.filter_for_app("probe")
        assert same_app.unreachable_consumer_channels == frozenset({"probeState"})


class TestTopicPrefixRoundTrip:
    """ADR-072: the resolved prefix survives generation → serialisation → load.

    Test Techniques Used:
        - Round-trip Testing: App.asyncapi() → load_schema() → SchemaRegistry.
        - Equivalence Partitioning: present / absent extension.
        - Boundary Value Analysis: single- vs multi-segment prefixes, and
          outer-slash normalisation.
        - Error Guessing: non-string, empty and wildcard prefixes.
    """

    @staticmethod
    def _doc(prefix: str | None = None) -> dict[str, Any]:
        """Build a minimal AsyncAPI document, optionally carrying a prefix."""
        address = f"{prefix or 'wiz2mqtt'}/desk/state"
        info: dict[str, Any] = {"title": "wiz2mqtt", "version": "1.0.0"}
        if prefix is not None:
            info["x-cosalette-topic-prefix"] = prefix
        return {
            "asyncapi": "3.0.0",
            "info": info,
            "channels": {
                "deskState": {
                    "address": address,
                    "x-cosalette-app": "wiz2mqtt",
                    "x-cosalette-archetype": "telemetry",
                    "messages": {"message": {"payload": {"type": "object"}}},
                }
            },
        }

    async def test_absent_extension_yields_none(self) -> None:
        """A pre-ADR-072 document parses with no prefix at all."""
        # Arrange / Act
        registry = await load_schema(self._doc())

        # Assert
        assert registry.topic_prefix is None

    async def test_absent_extension_falls_back_to_app_name(self) -> None:
        """The documented ``prefix or app_name`` fallback applies on read."""
        # Arrange / Act
        registry = await load_schema(self._doc())

        # Assert
        assert registry.resolved_topic_prefix == "wiz2mqtt"

    @pytest.mark.parametrize(
        "prefix",
        [
            pytest.param("homeassistant", id="single-segment"),
            pytest.param("house/wiz", id="two-segment"),
            pytest.param("a/b/c", id="three-segment"),
        ],
    )
    async def test_present_extension_is_recovered(self, prefix: str) -> None:
        """The extension round-trips verbatim."""
        # Arrange / Act
        registry = await load_schema(self._doc(prefix))

        # Assert
        assert registry.topic_prefix == prefix
        assert registry.resolved_topic_prefix == prefix

    @pytest.mark.parametrize(
        "prefix",
        [
            pytest.param("/house/wiz", id="leading-slash"),
            pytest.param("house/wiz/", id="trailing-slash"),
            pytest.param("/house/wiz/", id="both-slashes"),
        ],
    )
    async def test_outer_slashes_are_stripped(self, prefix: str) -> None:
        """Normalisation matches MqttSettings.topic_prefix's own stripping."""
        # Arrange / Act
        registry = await load_schema(self._doc(prefix))

        # Assert
        assert registry.topic_prefix == "house/wiz"

    async def test_device_names_are_prefix_aware(self) -> None:
        """HARD criterion: a deeper prefix must not rename the device."""
        # Arrange / Act
        registry = await load_schema(self._doc("house/wiz"))

        # Assert
        assert registry.device_names == frozenset({"desk"}), (
            f"Prefix leaked into device names: {sorted(registry.device_names)!r}"
        )

    async def test_generated_document_round_trips(self) -> None:
        """End-to-end: build a prefixed document and read the prefix back."""
        # Arrange
        from cosalette._app import App

        app = App(name="wiz2mqtt", version="1.0.0")

        @app.telemetry("uptime", interval=5)
        def uptime() -> int:
            return 1

        # Act
        registry = await load_schema(app.asyncapi(topic_prefix="house/wiz"))

        # Assert
        assert registry.topic_prefix == "house/wiz"
        assert registry.device_names == frozenset({"uptime"})

    @pytest.mark.parametrize(
        "prefix",
        [
            pytest.param("", id="empty"),
            pytest.param("/", id="slashes-only"),
            pytest.param(123, id="non-string"),
            pytest.param(None, id="null"),
        ],
    )
    async def test_unusable_prefix_rejected(self, prefix: object) -> None:
        """Technique: Error Guessing — a present key must carry a usable value."""
        # Arrange
        doc = self._doc("house/wiz")
        doc["info"]["x-cosalette-topic-prefix"] = prefix

        # Act / Assert
        with pytest.raises(SchemaLoadError, match="x-cosalette-topic-prefix"):
            await load_schema(doc)

    @pytest.mark.parametrize(
        "prefix",
        [
            pytest.param("house/+", id="plus-wildcard"),
            pytest.param("house/#", id="hash-wildcard"),
        ],
    )
    async def test_wildcard_prefix_rejected(self, prefix: str) -> None:
        """A prefix is a concrete path, never a subscription filter."""
        # Arrange
        doc = self._doc("house/wiz")
        doc["info"]["x-cosalette-topic-prefix"] = prefix

        # Act / Assert
        with pytest.raises(SchemaLoadError, match="wildcard"):
            await load_schema(doc)

    @pytest.mark.parametrize(
        "prefix",
        [
            pytest.param("smart home", id="space"),
            pytest.param("\u65e5\u672c", id="non-ascii"),
            pytest.param("house\nrogue", id="control-char"),
            pytest.param("house/\x00", id="null-byte"),
        ],
    )
    async def test_acl_unsafe_prefix_rejected(self, prefix: str) -> None:
        """A prefix outside the ACL-safe set is rejected at load, not deep in
        ACL generation (ADR-072).

        Technique: Error Guessing — characters the runtime once accepted but
        the ACL layer cannot render.  NUL is reported as an unsafe character,
        not an MQTT wildcard.
        """
        # Arrange
        doc = self._doc("house/wiz")
        doc["info"]["x-cosalette-topic-prefix"] = prefix

        # Act / Assert
        with pytest.raises(SchemaLoadError, match="may only contain"):
            await load_schema(doc)
