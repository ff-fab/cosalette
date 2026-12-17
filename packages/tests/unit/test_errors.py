"""Tests for cosalette._errors — structured error publication.

Test Techniques Used:
    - Specification-based Testing: ErrorPayload construction and serialisation
    - State-based Testing: ErrorPublisher publication to correct topics
    - Mock-based Isolation: MockMqttClient records publish calls
    - Clock Injection: Deterministic timestamps via injected clock callable
    - Exception Safety: _safe_publish swallows and logs errors
    - Equivalence Partitioning: not-connected vs. other publish failures
"""

from __future__ import annotations

import json
import logging
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta

import pytest

from cosalette._errors import ErrorPayload, ErrorPublisher, build_error_payload
from cosalette._mqtt import MqttNotConnectedError
from cosalette._runners._command_errors import (
    _FRAMEWORK_ERROR_TYPE_MAP,
    FRAMEWORK_DISCLOSED_ERRORS,
    InvalidJsonError,
    MissingSubKeyError,
    PayloadValidationError,
    UnknownSubCommandError,
)
from cosalette.testing import MockMqttClient

pytestmark = pytest.mark.unit

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

FIXED_DT = datetime(2026, 2, 14, 12, 0, 0, tzinfo=UTC)
FIXED_ISO = FIXED_DT.isoformat()


class _AppError(Exception):
    """App exception used for the empty-message boundary tests."""


def _fixed_clock() -> datetime:
    """Return a deterministic datetime for testing."""
    return FIXED_DT


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


# mock_mqtt fixture provided by cosalette.testing._plugin


@pytest.fixture
def publisher(mock_mqtt: MockMqttClient) -> ErrorPublisher:
    """ErrorPublisher wired to a MockMqttClient with a fixed clock."""
    return ErrorPublisher(
        mqtt=mock_mqtt,
        topic_prefix="test/app",
        clock=_fixed_clock,
    )


# ---------------------------------------------------------------------------
# ErrorPayload
# ---------------------------------------------------------------------------


class TestErrorPayload:
    """ErrorPayload value object tests.

    Technique: Specification-based Testing — verifying immutability,
    defaults, and JSON serialisation.
    """

    async def test_construction_with_all_fields(self) -> None:
        """ErrorPayload stores all fields correctly."""
        payload = ErrorPayload(
            error_type="sensor_failure",
            message="Sensor offline",
            device="temp_1",
            timestamp=FIXED_ISO,
            details={"code": 42},
        )
        assert payload.error_type == "sensor_failure"
        assert payload.message == "Sensor offline"
        assert payload.device == "temp_1"
        assert payload.timestamp == FIXED_ISO
        assert payload.details == {"code": 42}

    async def test_default_details_is_empty_dict(self) -> None:
        """details defaults to an empty dict when not provided."""
        payload = ErrorPayload(
            error_type="error",
            message="boom",
            device=None,
            timestamp=FIXED_ISO,
        )
        assert payload.details == {}

    async def test_device_can_be_none(self) -> None:
        """device=None is a valid value (no device context)."""
        payload = ErrorPayload(
            error_type="error",
            message="boom",
            device=None,
            timestamp=FIXED_ISO,
        )
        assert payload.device is None

    async def test_to_json_produces_valid_json_with_correct_keys(self) -> None:
        """to_json() returns valid JSON containing all payload fields."""
        payload = ErrorPayload(
            error_type="timeout",
            message="Request timed out",
            device="gateway",
            timestamp=FIXED_ISO,
            details={"elapsed_ms": 5000},
        )
        raw = payload.to_json()
        parsed = json.loads(raw)
        assert parsed == {
            "error_type": "timeout",
            "message": "Request timed out",
            "device": "gateway",
            "timestamp": FIXED_ISO,
            "id": "",
            "details": {"elapsed_ms": 5000},
        }

    async def test_to_json_device_none_serialised_as_null(self) -> None:
        """When device is None, JSON serialises it as null."""
        payload = ErrorPayload(
            error_type="error",
            message="oops",
            device=None,
            timestamp=FIXED_ISO,
        )
        parsed = json.loads(payload.to_json())
        assert parsed["device"] is None

    async def test_frozen_immutable(self) -> None:
        """Frozen dataclass raises on attribute assignment."""
        payload = ErrorPayload(
            error_type="error",
            message="boom",
            device=None,
            timestamp=FIXED_ISO,
        )
        with pytest.raises(FrozenInstanceError):
            payload.error_type = "changed"  # ty: ignore[invalid-assignment]


# ---------------------------------------------------------------------------
# build_error_payload
# ---------------------------------------------------------------------------


class TestBuildErrorPayload:
    """build_error_payload() function tests.

    Technique: Specification-based Testing — verifying mapping logic,
    fallbacks, and parameter pass-through.
    """

    async def test_basic_error_fallback_type(self) -> None:
        """Unknown exception type falls back to 'error'."""
        payload = build_error_payload(
            RuntimeError("something broke"),
            clock=_fixed_clock,
        )
        assert payload.error_type == "error"
        # Default (non-verbose): message is the class name, not str(error).
        assert payload.message == "RuntimeError"

    async def test_default_message_omits_raw_exception_text(self) -> None:
        """Non-verbose payloads carry only the class name (LEAK-01).

        Technique: Error Guessing — a downstream exception carrying secrets
        must not be serialised into the broker-visible payload.
        """
        payload = build_error_payload(
            ValueError("DB auth failed: password=hunter2 token=ghp_SECRET"),
            clock=_fixed_clock,
        )
        assert payload.message == "ValueError"
        assert "hunter2" not in payload.to_json()

    async def test_verbose_includes_raw_message(self) -> None:
        """verbose=True restores the raw str(error) in the message."""
        payload = build_error_payload(
            ValueError("boom detail"),
            clock=_fixed_clock,
            verbose=True,
        )
        assert payload.message == "boom detail"

    async def test_disclose_messages_for_discloses_only_listed_types(self) -> None:
        """disclose_messages_for=... discloses only explicitly listed types.

        Technique: Specification-based Testing — F-DP1/ADR-091 decoupling:
        message disclosure is decided independently of error_type_map.
        """

        class SensorError(Exception): ...

        disclosed = build_error_payload(
            SensorError("sensor offline, secret=xyz"),
            error_type_map={SensorError: "sensor_failure"},
            disclose_messages_for=frozenset({SensorError}),
            clock=_fixed_clock,
        )
        assert disclosed.message == "sensor offline, secret=xyz"

        redacted = build_error_payload(
            RuntimeError("unrelated"),
            disclose_messages_for=frozenset({SensorError}),
            clock=_fixed_clock,
        )
        assert redacted.message == "RuntimeError"

    async def test_disclose_messages_for_empty_set_discloses_nothing(self) -> None:
        """An explicit empty disclose_messages_for redacts even mapped types.

        Technique: Boundary Value Analysis — the empty-set edge case must
        publish the class name of a mapped type.
        """

        class SensorError(Exception): ...

        payload = build_error_payload(
            SensorError("sensor offline"),
            error_type_map={SensorError: "sensor_failure"},
            disclose_messages_for=frozenset(),
            clock=_fixed_clock,
        )
        assert payload.message == "SensorError"

    @pytest.mark.parametrize(
        ("mapped", "disclose_set", "verbose", "expected"),
        [
            pytest.param(False, None, False, "_AppError", id="unmapped-default"),
            pytest.param(True, None, False, "_AppError", id="mapped-default"),
            pytest.param(True, frozenset(), False, "_AppError", id="mapped-empty"),
            pytest.param(False, {_AppError}, False, "secret=1", id="listed-unmapped"),
            pytest.param(True, {_AppError}, False, "secret=1", id="listed-mapped"),
            pytest.param(True, {ValueError}, False, "_AppError", id="other-listed"),
            pytest.param(False, None, True, "secret=1", id="verbose-default"),
        ],
    )
    async def test_disclosure_decision_table(
        self,
        mapped: bool,
        disclose_set: set[type[Exception]] | frozenset[type[Exception]] | None,
        verbose: bool,
        expected: str,
    ) -> None:
        """Only listing the type (or verbose) discloses; the map only labels.

        Technique: Decision Table — error_type_map membership x
        disclose_messages_for (None / empty / listed / other) x verbose
        (ADR-091).
        """
        # Arrange
        type_map: dict[type[Exception], str] = {_AppError: "app"} if mapped else {}
        disclose = None if disclose_set is None else frozenset(disclose_set)

        # Act
        payload = build_error_payload(
            _AppError("secret=1"),
            error_type_map=type_map,
            disclose_messages_for=disclose,
            verbose=verbose,
            clock=_fixed_clock,
        )

        # Assert
        assert payload.error_type == ("app" if mapped else "error")
        assert payload.message == expected

    @pytest.mark.parametrize(
        "error",
        [
            pytest.param(InvalidJsonError("Invalid JSON payload"), id="invalid-json"),
            pytest.param(MissingSubKeyError("missing 'action'"), id="missing-sub"),
            pytest.param(UnknownSubCommandError("unknown 'x'"), id="unknown-sub"),
            pytest.param(PayloadValidationError("Payload invalid"), id="payload"),
            pytest.param(TimeoutError("watchdog"), id="timeout"),
        ],
    )
    async def test_framework_errors_publish_class_name_by_default(
        self, error: Exception
    ) -> None:
        """Framework errors keep their label but not their message by default.

        Technique: Equivalence Partitioning — every framework-labelled type
        is in the "not disclosed" partition when no set is given (ADR-091).
        """
        # Act
        payload = build_error_payload(
            error, error_type_map=_FRAMEWORK_ERROR_TYPE_MAP, clock=_fixed_clock
        )

        # Assert
        assert payload.error_type == _FRAMEWORK_ERROR_TYPE_MAP[type(error)]
        assert payload.message == type(error).__name__

    @pytest.mark.parametrize(
        ("error", "disclosed"),
        [
            pytest.param(InvalidJsonError("Invalid JSON"), True, id="invalid-json"),
            pytest.param(MissingSubKeyError("missing"), True, id="missing-sub"),
            pytest.param(UnknownSubCommandError("unknown"), True, id="unknown-sub"),
            pytest.param(PayloadValidationError("invalid"), True, id="payload"),
            pytest.param(TimeoutError("watchdog"), False, id="timeout-not-listed"),
        ],
    )
    async def test_framework_disclosed_errors_opt_in(
        self, error: Exception, disclosed: bool
    ) -> None:
        """FRAMEWORK_DISCLOSED_ERRORS discloses the framework's own messages.

        Technique: Decision Table — the builtin TimeoutError stays undisclosed
        because the set does not list it (ADR-091 point 4).
        """
        # Act
        payload = build_error_payload(
            error,
            error_type_map=_FRAMEWORK_ERROR_TYPE_MAP,
            disclose_messages_for=FRAMEWORK_DISCLOSED_ERRORS,
            clock=_fixed_clock,
        )

        # Assert
        assert payload.message == (str(error) if disclosed else type(error).__name__)

    async def test_verbose_overrides_disclose_messages_for(self) -> None:
        """verbose=True always discloses, even with an empty disclosure set."""
        payload = build_error_payload(
            ValueError("boom detail"),
            disclose_messages_for=frozenset(),
            verbose=True,
            clock=_fixed_clock,
        )
        assert payload.message == "boom detail"

    async def test_disclose_messages_for_without_error_type_map(self) -> None:
        """A type in disclose_messages_for but absent from error_type_map is
        disclosed with fallback error_type 'error'.

        Technique: Specification-based Testing — F-DP1 pure decoupling:
        disclosure and labeling are fully independent; a type need not be
        mapped to have its message published.
        """

        class SensorError(Exception): ...

        payload = build_error_payload(
            SensorError("sensor offline, secret=xyz"),
            disclose_messages_for=frozenset({SensorError}),
            clock=_fixed_clock,
        )
        assert payload.error_type == "error"
        assert payload.message == "sensor offline, secret=xyz"

    async def test_disclose_messages_for_exact_type_not_subclass(self) -> None:
        """disclose_messages_for uses exact type() matching — subclasses are not
        disclosed even when their base class is in the set.

        Technique: Specification-based Testing — documents exact-type semantics
        to prevent silent misconfiguration (e.g. frozenset({OSError}) does not
        disclose ConnectionError subclass instances, CWE-209 safe-fail).
        """

        class BaseError(Exception): ...

        class SubError(BaseError): ...

        payload = build_error_payload(
            SubError("sub detail"),
            disclose_messages_for=frozenset({BaseError}),
            clock=_fixed_clock,
        )
        assert payload.message == "SubError"  # redacted: SubError ∉ set

        disclosed = build_error_payload(
            SubError("sub detail"),
            disclose_messages_for=frozenset({SubError}),
            clock=_fixed_clock,
        )
        assert disclosed.message == "sub detail"  # disclosed: SubError ∈ set

    @pytest.mark.parametrize(
        ("text", "disclose", "expected"),
        [
            pytest.param("", True, "_AppError", id="disclosed-empty"),
            pytest.param("x", True, "x", id="disclosed-one-char"),
            pytest.param("", False, "_AppError", id="undisclosed-empty"),
            pytest.param("x", False, "_AppError", id="undisclosed-one-char"),
        ],
    )
    async def test_message_length_boundary_by_disclosure(
        self, text: str, disclose: bool, expected: str
    ) -> None:
        """Disclosed empty messages fall back to the class name.

        Technique: Boundary Value Analysis on message length (0 vs 1)
        crossed with disclosure state (Decision Table).
        """
        # Arrange
        disclosed_types = frozenset[type[Exception]]({_AppError} if disclose else set())

        # Act
        payload = build_error_payload(
            _AppError(text),
            disclose_messages_for=disclosed_types,
            clock=_fixed_clock,
        )

        # Assert
        assert payload.message == expected

    async def test_framework_timeout_with_empty_text_publishes_class_name(
        self,
    ) -> None:
        """A bare TimeoutError() under the framework map is never ""."""
        # Act
        payload = build_error_payload(
            TimeoutError(),
            error_type_map=_FRAMEWORK_ERROR_TYPE_MAP,
            clock=_fixed_clock,
        )

        # Assert
        assert payload.error_type == "timeout"
        assert payload.message == "TimeoutError"

    async def test_disclosed_empty_message_is_redacted_class_name(self) -> None:
        """Redaction (ADR-085) still runs on the class-name fallback."""
        # Arrange
        seen: list[str] = []

        def redact(text: str) -> str:
            seen.append(text)
            return text.replace("App", "***")

        # Act
        payload = build_error_payload(
            _AppError(),
            disclose_messages_for=frozenset({_AppError}),
            redact=redact,
            clock=_fixed_clock,
        )

        # Assert
        assert seen == ["_AppError"]
        assert payload.message == "_***Error"

    async def test_verbose_empty_message_is_class_name(self) -> None:
        """verbose=True with an empty str(error) still publishes a message."""
        # Act
        payload = build_error_payload(_AppError(), verbose=True, clock=_fixed_clock)

        # Assert
        assert payload.message == "_AppError"

    @pytest.mark.parametrize("verbose", [False, True])
    async def test_empty_redacted_message_falls_back_to_class_name(
        self, verbose: bool
    ) -> None:
        """A redactor that removes all text cannot publish an empty message."""
        payload = build_error_payload(
            _AppError(),
            disclose_messages_for=frozenset({_AppError}),
            verbose=verbose,
            redact=lambda _: "",
            clock=_fixed_clock,
        )

        assert payload.message == "_AppError"

    async def test_correlation_id_echoed_into_payload(self) -> None:
        """A supplied correlation id appears in the payload."""
        payload = build_error_payload(
            RuntimeError("x"),
            clock=_fixed_clock,
            correlation_id="abc123def456",
        )
        assert payload.id == "abc123def456"

    async def test_custom_error_type_map(self) -> None:
        """error_type_map maps exception class to custom type string."""

        class SensorError(Exception): ...

        payload = build_error_payload(
            SensorError("sensor offline"),
            error_type_map={SensorError: "sensor_failure"},
            clock=_fixed_clock,
        )
        assert payload.error_type == "sensor_failure"

    async def test_unknown_error_type_falls_back(self) -> None:
        """Exception not in error_type_map falls back to 'error'."""

        class SensorError(Exception): ...

        class OtherError(Exception): ...

        payload = build_error_payload(
            OtherError("unknown"),
            error_type_map={SensorError: "sensor_failure"},
            clock=_fixed_clock,
        )
        assert payload.error_type == "error"

    async def test_device_parameter_passed_through(self) -> None:
        """device kwarg appears in the resulting payload."""
        payload = build_error_payload(
            ValueError("bad value"),
            device="actuator_1",
            clock=_fixed_clock,
        )
        assert payload.device == "actuator_1"

    async def test_details_passed_through_to_payload(self) -> None:
        """Caller-supplied details appear in the payload."""
        error = ValueError("sensor fault")
        payload = build_error_payload(error, details={"sensor_id": "temp-01"})
        assert payload.details == {"sensor_id": "temp-01"}

    async def test_clock_injection_deterministic_timestamp(self) -> None:
        """Injected clock produces an exact, deterministic timestamp."""
        payload = build_error_payload(
            RuntimeError("tick"),
            clock=_fixed_clock,
        )
        assert payload.timestamp == FIXED_ISO

    async def test_default_clock_timestamp_close_to_now(self) -> None:
        """Without clock injection, timestamp is close to current time."""
        before = datetime.now(UTC)
        payload = build_error_payload(RuntimeError("now"))
        after = datetime.now(UTC)

        ts = datetime.fromisoformat(payload.timestamp)
        assert ts.utcoffset() == timedelta(0)
        assert before <= ts.astimezone(UTC) <= after


# ---------------------------------------------------------------------------
# ErrorPublisher
# ---------------------------------------------------------------------------


class TestErrorPublisher:
    """ErrorPublisher service tests.

    Technique: State-based Testing with MockMqttClient — verify
    published topics, payloads, QoS, and retain flags.
    """

    async def test_publishes_to_global_topic(
        self,
        publisher: ErrorPublisher,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """Always publishes to {prefix}/error."""
        await publisher.publish(RuntimeError("boom"))
        topics = [t for t, _, _, _ in mock_mqtt.published]
        assert "test/app/error" in topics

    async def test_publishes_to_device_topic_when_device_provided(
        self,
        publisher: ErrorPublisher,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """Publishes to {prefix}/{device}/error when device is given."""
        await publisher.publish(RuntimeError("boom"), device="blind")
        topics = [t for t, _, _, _ in mock_mqtt.published]
        assert "test/app/error" in topics
        assert "test/app/blind/error" in topics

    async def test_no_device_topic_when_device_is_none(
        self,
        publisher: ErrorPublisher,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """Does NOT publish device topic when device is None."""
        await publisher.publish(RuntimeError("boom"))
        assert len(mock_mqtt.published) == 1
        assert mock_mqtt.published[0][0] == "test/app/error"

    async def test_qos_1_and_retain_false(
        self,
        publisher: ErrorPublisher,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """All publishes use QoS 1 and retain=False."""
        await publisher.publish(RuntimeError("boom"), device="sensor")
        for _, _, retain, qos in mock_mqtt.published:
            assert retain is False
            assert qos == 1

    async def test_payload_is_valid_json_matching_schema(
        self,
        publisher: ErrorPublisher,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """Published payload is valid JSON with expected keys."""
        await publisher.publish(RuntimeError("boom"), device="blind")
        _, payload_str, _, _ = mock_mqtt.published[0]
        parsed = json.loads(payload_str)
        assert parsed["error_type"] == "error"
        assert parsed["message"] == "RuntimeError"
        assert parsed["device"] == "blind"
        assert parsed["timestamp"] == FIXED_ISO
        assert parsed["details"] == {}

    async def test_details_are_attached_to_payload(
        self,
        publisher: ErrorPublisher,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """details= lands in the payload's details object (ADR-081 marker).

        Technique: Specification-based Testing.
        """
        # Act
        await publisher.publish(
            RuntimeError("boom"),
            device="radon",
            details={"task_failure": True, "task": "telemetry:radon"},
        )

        # Assert
        parsed = json.loads(mock_mqtt.published[0][1])
        assert parsed["details"] == {"task_failure": True, "task": "telemetry:radon"}

    @pytest.mark.parametrize(
        ("log_traceback", "expect_exc_info"), [(True, True), (False, False)]
    )
    async def test_log_traceback_controls_warning_exc_info(
        self,
        publisher: ErrorPublisher,
        caplog: pytest.LogCaptureFixture,
        log_traceback: bool,
        expect_exc_info: bool,
    ) -> None:
        """log_traceback=False drops the traceback from the local WARNING.

        Technique: Equivalence Partitioning — both flag values.
        """
        # Act
        with caplog.at_level(logging.WARNING, logger="cosalette._errors"):
            await publisher.publish(RuntimeError("boom"), log_traceback=log_traceback)

        # Assert
        (record,) = [
            r for r in caplog.records if r.getMessage().startswith("Publishing error")
        ]
        assert bool(record.exc_info) is expect_exc_info

    async def test_default_publish_omits_raw_message(
        self,
        publisher: ErrorPublisher,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """A default publisher must not leak str(error) to the broker (LEAK-01)."""
        await publisher.publish(
            ValueError("password=hunter2 token=ghp_SECRET"), device="blind"
        )
        _, payload_str, _, _ = mock_mqtt.published[0]
        parsed = json.loads(payload_str)
        assert parsed["message"] == "ValueError"
        assert "hunter2" not in payload_str
        assert parsed["id"]  # correlation id present for local log matching

    async def test_verbose_publisher_includes_raw_message(
        self,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """verbose=True restores str(error) on the topic."""
        pub = ErrorPublisher(
            mqtt=mock_mqtt,
            topic_prefix="app",
            clock=_fixed_clock,
            verbose=True,
        )
        await pub.publish(ValueError("boom detail"))
        _, payload_str, _, _ = mock_mqtt.published[0]
        assert json.loads(payload_str)["message"] == "boom detail"

    async def test_pluggable_error_type_map_flows_through(
        self,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """error_type_map on publisher flows through to payload."""

        class CustomError(Exception): ...

        pub = ErrorPublisher(
            mqtt=mock_mqtt,
            topic_prefix="app",
            error_type_map={CustomError: "custom_error"},
            clock=_fixed_clock,
        )
        await pub.publish(CustomError("custom fail"))
        _, payload_str, _, _ = mock_mqtt.published[0]
        parsed = json.loads(payload_str)
        assert parsed["error_type"] == "custom_error"

    async def test_disclose_messages_for_flows_through(
        self,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """disclose_messages_for on publisher decouples disclosure from labeling."""

        class SensorError(Exception): ...

        pub = ErrorPublisher(
            mqtt=mock_mqtt,
            topic_prefix="app",
            error_type_map={SensorError: "sensor_failure"},
            disclose_messages_for=frozenset({SensorError}),
            clock=_fixed_clock,
        )
        await pub.publish(SensorError("sensor offline, secret=xyz"))
        _, payload_str, _, _ = mock_mqtt.published[0]
        parsed = json.loads(payload_str)
        assert parsed["error_type"] == "sensor_failure"
        assert parsed["message"] == "sensor offline, secret=xyz"

    async def test_disclose_messages_for_empty_set_redacts_mapped_type(
        self,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """An explicit empty disclose_messages_for redacts even mapped types."""

        class SensorError(Exception): ...

        pub = ErrorPublisher(
            mqtt=mock_mqtt,
            topic_prefix="app",
            error_type_map={SensorError: "sensor_failure"},
            disclose_messages_for=frozenset(),
            clock=_fixed_clock,
        )
        await pub.publish(SensorError("sensor offline"))
        _, payload_str, _, _ = mock_mqtt.published[0]
        parsed = json.loads(payload_str)
        assert parsed["message"] == "SensorError"

    async def test_default_publisher_does_not_disclose_mapped_type(
        self,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """disclose_messages_for=None (default) publishes label + class name.

        Technique: Specification-based Testing — the label map never implies
        disclosure (ADR-091).
        """

        class SensorError(Exception): ...

        pub = ErrorPublisher(
            mqtt=mock_mqtt,
            topic_prefix="app",
            error_type_map={SensorError: "sensor_failure"},
            clock=_fixed_clock,
        )
        await pub.publish(SensorError("sensor offline"))
        _, payload_str, _, _ = mock_mqtt.published[0]
        parsed = json.loads(payload_str)
        assert parsed["error_type"] == "sensor_failure"
        assert parsed["message"] == "SensorError"

    async def test_verbose_overrides_publisher_disclose_messages_for(
        self,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """verbose=True on the publisher always discloses regardless of the set."""
        pub = ErrorPublisher(
            mqtt=mock_mqtt,
            topic_prefix="app",
            disclose_messages_for=frozenset(),
            verbose=True,
            clock=_fixed_clock,
        )
        await pub.publish(ValueError("boom detail"))
        _, payload_str, _, _ = mock_mqtt.published[0]
        assert json.loads(payload_str)["message"] == "boom detail"

    async def test_disclose_messages_for_without_error_type_map_publisher(
        self,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """A type disclosed but absent from error_type_map gets error_type 'error'.

        Technique: Specification-based Testing — F-DP1 pure decoupling at
        the publisher layer: disclosure and labeling are fully independent.
        """

        class SensorError(Exception): ...

        pub = ErrorPublisher(
            mqtt=mock_mqtt,
            topic_prefix="app",
            disclose_messages_for=frozenset({SensorError}),
            clock=_fixed_clock,
        )
        await pub.publish(SensorError("sensor offline"))
        _, payload_str, _, _ = mock_mqtt.published[0]
        parsed = json.loads(payload_str)
        assert parsed["error_type"] == "error"
        assert parsed["message"] == "sensor offline"

    async def test_clock_injection_flows_through(
        self,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """Clock on publisher flows through to payload timestamp."""
        custom_dt = datetime(2025, 1, 1, 0, 0, 0, tzinfo=UTC)
        pub = ErrorPublisher(
            mqtt=mock_mqtt,
            topic_prefix="app",
            clock=lambda: custom_dt,
        )
        await pub.publish(RuntimeError("tick"))
        _, payload_str, _, _ = mock_mqtt.published[0]
        parsed = json.loads(payload_str)
        assert parsed["timestamp"] == custom_dt.isoformat()

    async def test_logs_warning_when_publishing(
        self,
        publisher: ErrorPublisher,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """publish() logs at WARNING level."""
        with caplog.at_level(logging.WARNING, logger="cosalette._errors"):
            await publisher.publish(RuntimeError("warn me"))
        assert any("warn me" in r.message for r in caplog.records)

    async def test_logs_warning_with_real_traceback(
        self,
        publisher: ErrorPublisher,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """publish() captures the real traceback via exc_info=error.

        Python >=3.2 logging converts a BaseException passed via exc_info= to
        (type, e, e.__traceback__) before consulting sys.exc_info(), so the
        traceback is present in the log record even outside an except block.

        Regression guard: changing exc_info=error to exc_info=True outside an
        except block would silently lose the traceback; this test catches that.
        """
        try:
            raise RuntimeError("traceback test")
        except RuntimeError as exc:
            captured = exc

        with caplog.at_level(logging.WARNING, logger="cosalette._errors"):
            await publisher.publish(captured)

        warning_records = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert warning_records, "Expected at least one WARNING log record"
        record = warning_records[0]
        assert isinstance(record.exc_info, tuple), (
            "exc_info must be set on the log record"
        )
        _, _, tb = record.exc_info
        assert tb is not None, (
            "exc_info=error did not capture the real traceback. "
            "Check that exc_info is passed a BaseException instance, not exc_info=True."
        )
        assert any(r.levelno == logging.WARNING for r in caplog.records)


class TestSafePublish:
    """_safe_publish exception-safety tests.

    Technique: Exception Safety — verifying fire-and-forget semantics.
    """

    async def test_swallows_mqtt_publish_exception(
        self,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """_safe_publish catches exceptions from mqtt.publish."""
        mock_mqtt.raise_on_publish = ConnectionError("broker down")
        pub = ErrorPublisher(
            mqtt=mock_mqtt,
            topic_prefix="app",
            clock=_fixed_clock,
        )
        # Should not raise
        await pub.publish(RuntimeError("boom"))

    async def test_logs_swallowed_exception(
        self,
        mock_mqtt: MockMqttClient,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """_safe_publish logs the swallowed exception."""
        mock_mqtt.raise_on_publish = ConnectionError("broker down")
        pub = ErrorPublisher(
            mqtt=mock_mqtt,
            topic_prefix="app",
            clock=_fixed_clock,
        )
        with caplog.at_level(logging.ERROR, logger="cosalette._errors"):
            await pub.publish(RuntimeError("boom"))
        assert any("Failed to publish error" in r.message for r in caplog.records)

    @pytest.mark.parametrize(
        ("failure", "expected_level"),
        [
            (MqttNotConnectedError("MqttClient is not connected"), logging.DEBUG),
            (ConnectionError("broker down"), logging.ERROR),
        ],
    )
    async def test_publish_failure_log_level_by_cause(
        self,
        mock_mqtt: MockMqttClient,
        caplog: pytest.LogCaptureFixture,
        failure: Exception,
        expected_level: int,
    ) -> None:
        """A missing connection logs DEBUG without traceback; other failures ERROR.

        Technique: Equivalence Partitioning — transport-not-connected vs.
        any other publish failure.
        """
        mock_mqtt.raise_on_publish = failure
        pub = ErrorPublisher(mqtt=mock_mqtt, topic_prefix="app", clock=_fixed_clock)

        with caplog.at_level(logging.DEBUG, logger="cosalette._errors"):
            await pub._safe_publish("app/error", "{}")

        assert [r.levelno for r in caplog.records] == [expected_level]
        assert (caplog.records[0].exc_info is not None) == (
            expected_level == logging.ERROR
        )

    async def test_swallows_payload_build_failure(
        self,
        mock_mqtt: MockMqttClient,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """publish() swallows exceptions from payload building/serialisation.

        Technique: Error Guessing — the clock callable raises, simulating
        a failure *before* the MQTT layer is reached.
        """

        def _broken_clock() -> datetime:
            raise RuntimeError("clock exploded")

        pub = ErrorPublisher(
            mqtt=mock_mqtt,
            topic_prefix="app",
            clock=_broken_clock,
        )
        # Should not raise — fire-and-forget covers the full pipeline
        with caplog.at_level(logging.ERROR, logger="cosalette._errors"):
            await pub.publish(RuntimeError("boom"))
        assert mock_mqtt.publish_count == 0
        assert any("Failed to build error payload" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# TestRootDeviceErrors — root device error publication
# ---------------------------------------------------------------------------


class TestRootDeviceErrors:
    """Tests for root-level device error publication.

    When ``is_root=True``, the per-device error topic is skipped
    because it would be identical to the global error topic.

    Technique: State-based Testing — MockMqttClient records
    published topics for assertion.
    """

    async def test_root_device_skips_per_device_topic(
        self,
        publisher: ErrorPublisher,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """Root device only publishes to global error topic."""
        await publisher.publish(
            RuntimeError("oops"),
            device="sensor",
            is_root=True,
        )
        topics = [t for t, _, _, _ in mock_mqtt.published]
        assert "test/app/error" in topics
        # Per-device topic should be skipped for root devices
        assert "test/app/sensor/error" not in topics
        assert len(topics) == 1

    async def test_named_device_still_publishes_both(
        self,
        publisher: ErrorPublisher,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """Named device still publishes to both global and per-device topics."""
        await publisher.publish(
            RuntimeError("oops"),
            device="blind",
            is_root=False,
        )
        topics = [t for t, _, _, _ in mock_mqtt.published]
        assert "test/app/error" in topics
        assert "test/app/blind/error" in topics

    async def test_root_device_payload_still_includes_device_name(
        self,
        publisher: ErrorPublisher,
        mock_mqtt: MockMqttClient,
    ) -> None:
        """Root device error payload JSON still contains the device name."""
        await publisher.publish(
            RuntimeError("oops"),
            device="sensor",
            is_root=True,
        )
        _, payload_str, _, _ = mock_mqtt.published[0]
        parsed = json.loads(payload_str)
        assert parsed["device"] == "sensor"
