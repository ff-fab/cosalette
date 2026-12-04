"""Unit tests for cosalette._settings — configuration models.

Test Techniques Used:
    - Specification-based Testing: Default values and field
      constraints
    - Boundary Value Analysis: Port range, reconnect interval
    - Environment Override: monkeypatch for env var injection
    - Validation Error: pydantic constraint violations
    - Equivalence Partitioning / Error Guessing: LoggingSettings.levels inputs
"""

from __future__ import annotations

from typing import Literal

import pytest
from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import SettingsError

from cosalette._settings import (
    LoggingSettings,
    MqttSettings,
    Settings,
)

pytestmark = pytest.mark.unit


class TestMqttSettingsDefaults:
    """Verify all MQTT default values.

    Technique: Specification-based Testing.
    """

    def test_host_defaults_to_localhost(self) -> None:
        """Default host is localhost."""
        s = MqttSettings()
        assert s.host == "localhost"

    def test_port_defaults_to_1883(self) -> None:
        """Default port is standard MQTT port."""
        s = MqttSettings()
        assert s.port == 1883

    def test_username_defaults_to_none(self) -> None:
        """Default username is None (no auth)."""
        s = MqttSettings()
        assert s.username is None

    def test_password_defaults_to_none(self) -> None:
        """Default password is None (no auth)."""
        s = MqttSettings()
        assert s.password is None

    def test_client_id_defaults_to_empty(self) -> None:
        """Default client_id is empty string."""
        s = MqttSettings()
        assert s.client_id == ""

    def test_reconnect_interval_defaults_to_5(self) -> None:
        """Default reconnect interval is 5 seconds."""
        s = MqttSettings()
        assert s.reconnect_interval == 5.0

    def test_reconnect_max_interval_defaults_to_300(self) -> None:
        """Default reconnect max interval is 300 seconds (5 minutes)."""
        s = MqttSettings()
        assert s.reconnect_max_interval == 300.0

    def test_topic_prefix_defaults_to_empty(self) -> None:
        """Default topic_prefix is empty string."""
        s = MqttSettings()
        assert s.topic_prefix == ""

    def test_tls_defaults_to_enabled(self) -> None:
        """TLS is on by default (ADR-062, F-CU1) as of 0.7.0.

        Brokers without TLS support — including most local/dev brokers —
        require an explicit tls=False (or MQTT__TLS=false) opt-out.
        """
        s = MqttSettings()
        assert s.tls is True
        assert s.tls_ca_file is None
        assert s.tls_cert_file is None
        assert s.tls_key_file is None

    def test_tls_can_be_explicitly_disabled(self) -> None:
        """Explicit tls=False opts out of the secure-by-default posture."""
        s = MqttSettings(tls=False)
        assert s.tls is False


class TestMqttSettingsValidation:
    """Field constraint validation for MqttSettings.

    Technique: Boundary Value Analysis.
    """

    def test_port_zero_is_invalid(self) -> None:
        """Port 0 is below minimum (ge=1)."""
        with pytest.raises(ValidationError):
            MqttSettings(port=0)

    def test_port_65536_is_invalid(self) -> None:
        """Port 65536 is above maximum (le=65535)."""
        with pytest.raises(ValidationError):
            MqttSettings(port=65536)

    def test_port_1_is_valid(self) -> None:
        """Port 1 is the minimum valid port."""
        s = MqttSettings(port=1)
        assert s.port == 1

    def test_port_65535_is_valid(self) -> None:
        """Port 65535 is the maximum valid port."""
        s = MqttSettings(port=65535)
        assert s.port == 65535

    def test_reconnect_interval_zero_is_invalid(self) -> None:
        """Reconnect interval must be > 0."""
        with pytest.raises(ValidationError):
            MqttSettings(reconnect_interval=0)

    def test_reconnect_interval_negative_is_invalid(
        self,
    ) -> None:
        """Negative reconnect interval is rejected."""
        with pytest.raises(ValidationError):
            MqttSettings(reconnect_interval=-1.0)

    def test_reconnect_max_interval_zero_is_invalid(self) -> None:
        """Max reconnect interval must be > 0."""
        with pytest.raises(ValidationError):
            MqttSettings(reconnect_max_interval=0)

    def test_reconnect_max_interval_negative_is_invalid(self) -> None:
        """Negative max reconnect interval is rejected."""
        with pytest.raises(ValidationError):
            MqttSettings(reconnect_max_interval=-1.0)

    def test_host_empty_is_invalid(self) -> None:
        """Empty host rejected — prevents opaque socket error.

        Technique: Boundary Value Analysis — empty string boundary.
        """
        with pytest.raises(ValidationError):
            MqttSettings(host="")

    def test_topic_prefix_with_plus_wildcard_rejected(self) -> None:
        """MQTT single-level wildcard in topic_prefix is invalid.

        Technique: Error Guessing — MQTT special characters.
        """
        with pytest.raises(ValidationError, match="wildcard"):
            MqttSettings(topic_prefix="home/+/set")

    def test_topic_prefix_with_hash_wildcard_rejected(self) -> None:
        """MQTT multi-level wildcard in topic_prefix is invalid.

        Technique: Error Guessing — MQTT special characters.
        """
        with pytest.raises(ValidationError, match="wildcard"):
            MqttSettings(topic_prefix="home/#")

    def test_topic_prefix_without_wildcards_accepted(self) -> None:
        """Normal topic prefix is accepted.

        Technique: Equivalence Partitioning — valid partition.
        """
        s = MqttSettings(topic_prefix="myapp/devices")
        assert s.topic_prefix == "myapp/devices"

    def test_topic_prefix_null_byte_rejected(self) -> None:
        """MQTT null character in topic_prefix is invalid per MQTT §4.7.

        Technique: Error Guessing — protocol-illegal character.  NUL is not a
        wildcard, so it is rejected as an unsafe character, not a wildcard.
        """
        with pytest.raises(ValidationError, match="may only contain"):
            MqttSettings(topic_prefix="home/\x00/set")

    def test_topic_prefix_space_rejected(self) -> None:
        """A space breaks broker ACL-file tokenisation, so it is rejected.

        Technique: Error Guessing — a space passes MQTT topic rules but cannot
        be represented safely in a generated Mosquitto ACL line (ADR-072).
        """
        with pytest.raises(ValidationError, match="may only contain"):
            MqttSettings(topic_prefix="smart home")

    def test_topic_prefix_non_ascii_rejected(self) -> None:
        """Non-ASCII characters fall outside the ACL-safe set.

        Technique: Equivalence Partitioning — invalid partition (ADR-072).
        """
        with pytest.raises(ValidationError, match="may only contain"):
            MqttSettings(topic_prefix="\u65e5\u672c")

    def test_topic_prefix_control_char_rejected(self) -> None:
        """Control characters would forge log records (CWE-117).

        Technique: Error Guessing — CR/LF injection surface.
        """
        with pytest.raises(ValidationError, match="may only contain"):
            MqttSettings(topic_prefix="home\nrogue")

    def test_topic_prefix_leading_trailing_slashes_stripped(self) -> None:
        """Leading/trailing slashes are normalised away.

        Technique: Boundary Value Analysis — slash boundaries.
        """
        s = MqttSettings(topic_prefix="/myapp/")
        assert s.topic_prefix == "myapp"

    def test_host_whitespace_only_is_invalid(self) -> None:
        """Whitespace-only host is rejected after stripping.

        Technique: Boundary Value Analysis — whitespace boundary.
        """
        with pytest.raises(ValidationError):
            MqttSettings(host="   ")

    def test_tls_client_cert_requires_key(self) -> None:
        """Client certificate and key must be configured as a pair.

        Technique: Error Path Testing.
        """
        with pytest.raises(ValidationError, match="tls_cert_file and tls_key_file"):
            MqttSettings(tls=True, tls_cert_file="/etc/mqtt/client.crt")

    def test_tls_client_key_requires_cert(self) -> None:
        """Client key without certificate is rejected.

        Technique: Error Path Testing.
        """
        with pytest.raises(ValidationError, match="tls_cert_file and tls_key_file"):
            MqttSettings(tls=True, tls_key_file="/etc/mqtt/client.key")

    def test_tls_client_cert_pair_is_valid(self) -> None:
        """Mutual TLS accepts certificate and key together."""
        s = MqttSettings(
            tls=True,
            tls_cert_file="/etc/mqtt/client.crt",
            tls_key_file="/etc/mqtt/client.key",
        )

        assert s.tls_cert_file == "/etc/mqtt/client.crt"
        assert s.tls_key_file == "/etc/mqtt/client.key"

    def test_tls_ca_file_blank_is_invalid(self) -> None:
        """Blank tls_ca_file fails fast — empty string breaks ssl setup.

        Technique: Boundary Value Analysis — blank string boundary.
        """
        with pytest.raises(ValidationError, match="tls_ca_file must not be blank"):
            MqttSettings(tls=True, tls_ca_file="")

    def test_tls_cert_file_blank_is_invalid(self) -> None:
        """Blank tls_cert_file fails fast at settings construction time.

        Technique: Error Path Testing.
        """
        with pytest.raises(ValidationError, match="tls_cert_file must not be blank"):
            MqttSettings(
                tls=True, tls_cert_file="", tls_key_file="/etc/mqtt/client.key"
            )

    def test_tls_files_without_tls_enabled_rejected(self) -> None:
        """TLS file paths set while tls=False would be silently ignored — reject early.

        Technique: Error Path Testing — misconfiguration fails fast.
        """
        with pytest.raises(
            ValidationError,
            match="tls_ca_file, tls_cert_file, and tls_key_file require tls=True",
        ):
            MqttSettings(tls=False, tls_ca_file="/etc/ssl/mqtt-ca.pem")


class TestMqttSettingsSecretStr:
    """SecretStr handling for password field.

    Technique: Specification-based Testing.
    """

    def test_password_is_secret_str(self) -> None:
        """Password field stores a SecretStr."""
        s = MqttSettings(password="hunter2")
        assert isinstance(s.password, SecretStr)

    def test_password_str_does_not_expose_value(
        self,
    ) -> None:
        """str() representation hides the secret."""
        s = MqttSettings(password="hunter2")
        assert s.password is not None
        assert "hunter2" not in str(s.password)

    def test_password_get_secret_value(self) -> None:
        """get_secret_value() reveals the actual password."""
        s = MqttSettings(password="hunter2")
        assert s.password is not None
        assert s.password.get_secret_value() == "hunter2"


class TestLoggingSettingsDefaults:
    """Verify all logging default values.

    Technique: Specification-based Testing.
    """

    def test_level_defaults_to_info(self) -> None:
        """Default log level is INFO."""
        s = LoggingSettings()
        assert s.level == "INFO"

    def test_format_defaults_to_json(self) -> None:
        """Default format is json for container environments."""
        s = LoggingSettings()
        assert s.format == "json"

    def test_file_defaults_to_none(self) -> None:
        """Default file is None (stderr only)."""
        s = LoggingSettings()
        assert s.file is None

    def test_backup_count_defaults_to_3(self) -> None:
        """Default backup count is 3."""
        s = LoggingSettings()
        assert s.backup_count == 3


class TestLoggingSettingsValidation:
    """Field constraint validation for LoggingSettings.

    Technique: Boundary Value Analysis.
    """

    def test_invalid_level_rejected(self) -> None:
        """An unrecognized level string is rejected."""
        with pytest.raises(ValidationError):
            LoggingSettings(level="TRACE")  # ty: ignore[invalid-argument-type]

    def test_invalid_format_rejected(self) -> None:
        """An unrecognized format string is rejected."""
        with pytest.raises(ValidationError):
            LoggingSettings(format="yaml")  # ty: ignore[invalid-argument-type]

    def test_negative_backup_count_rejected(self) -> None:
        """Negative backup_count is rejected (ge=0)."""
        with pytest.raises(ValidationError):
            LoggingSettings(backup_count=-1)


class TestSettingsDefaults:
    """Verify root Settings default values.

    Technique: Specification-based Testing.
    """

    def test_mqtt_is_mqtt_settings_instance(self) -> None:
        """Default mqtt is an MqttSettings instance."""
        s = Settings(_env_file=None)
        assert isinstance(s.mqtt, MqttSettings)

    def test_logging_is_logging_settings_instance(
        self,
    ) -> None:
        """Default logging is a LoggingSettings instance."""
        s = Settings(_env_file=None)
        assert isinstance(s.logging, LoggingSettings)

    def test_mqtt_defaults_propagate(self) -> None:
        """Nested MQTT defaults are preserved."""
        s = Settings(_env_file=None)
        assert s.mqtt.host == "localhost"
        assert s.mqtt.port == 1883

    def test_logging_defaults_propagate(self) -> None:
        """Nested logging defaults are preserved."""
        s = Settings(_env_file=None)
        assert s.logging.level == "INFO"
        assert s.logging.format == "json"


class TestSettingsEnvOverride:
    """Environment variable override for Settings.

    Technique: Environment Override via monkeypatch.
    """

    def test_mqtt_host_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """MQTT__HOST env var overrides default host."""
        monkeypatch.setenv("MQTT__HOST", "broker.test")
        s = Settings(_env_file=None)
        assert s.mqtt.host == "broker.test"

    def test_logging_level_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """LOGGING__LEVEL env var overrides default level."""
        monkeypatch.setenv("LOGGING__LEVEL", "DEBUG")
        s = Settings(_env_file=None)
        assert s.logging.level == "DEBUG"

    def test_mqtt_port_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """MQTT__PORT env var overrides default port."""
        monkeypatch.setenv("MQTT__PORT", "8883")
        s = Settings(_env_file=None)
        assert s.mqtt.port == 8883

    def test_mqtt_password_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """MQTT__PASSWORD env var sets SecretStr password."""
        monkeypatch.setenv("MQTT__PASSWORD", "s3cret")
        s = Settings(_env_file=None)
        assert s.mqtt.password is not None
        assert s.mqtt.password.get_secret_value() == "s3cret"

    def test_mqtt_tls_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """MQTT__TLS env var enables broker TLS."""
        monkeypatch.setenv("MQTT__TLS", "true")
        monkeypatch.setenv("MQTT__TLS_CA_FILE", "/etc/ssl/mqtt-ca.pem")
        s = Settings(_env_file=None)
        assert s.mqtt.tls is True
        assert s.mqtt.tls_ca_file == "/etc/ssl/mqtt-ca.pem"

    def test_bare_json_env_var_overrides_submodel(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Bare MQTT var (JSON) overrides the whole submodel — documented
        reserved-namespace behavior (CWE-15 surface)."""
        monkeypatch.setenv("MQTT", '{"host": "injected.test"}')
        s = Settings(_env_file=None)
        assert s.mqtt.host == "injected.test"

    def test_non_json_reserved_var_collision_raises_actionable_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Non-JSON collision on a reserved root name fails with guidance.

        Technique: Adversarial Testing — CI/DB tooling commonly exports
        variables like SCHEMA=public; the resulting SettingsError must point
        at the reserved-name collision instead of being opaque.
        """
        monkeypatch.setenv("SCHEMA", "public")
        with pytest.raises(SettingsError, match="reserved root environment"):
            Settings(_env_file=None)


class TestSettingsNestedDelimiter:
    """Verify __ delimiter works for nested env vars.

    Technique: Environment Override via monkeypatch.
    """

    def test_double_underscore_delimiter(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Double-underscore delimiter maps to nested fields."""
        monkeypatch.setenv("MQTT__HOST", "nested.test")
        monkeypatch.setenv("LOGGING__FORMAT", "text")
        s = Settings(_env_file=None)
        assert s.mqtt.host == "nested.test"
        assert s.logging.format == "text"


type _Level = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class _QuietLoggingSettings(LoggingSettings):
    """App default from the documented subclass pattern."""

    levels: dict[str, _Level] = Field(default={"asyncssh": "WARNING"})


class _QuietSettings(Settings):
    logging: _QuietLoggingSettings = Field(default_factory=_QuietLoggingSettings)  # ty: ignore[incompatible-mutable-override]


class TestLoggingSettingsLevels:
    """Per-logger overrides in ``LoggingSettings.levels``.

    Technique: Equivalence Partitioning (valid/invalid level values, env
    forms) and Error Guessing (non-string values, nested-merge pitfalls).
    """

    def test_default_is_empty(self) -> None:
        """No overrides by default, so behaviour is unchanged."""
        assert LoggingSettings().levels == {}

    def test_lowercase_value_normalised(self) -> None:
        """Level names are case-insensitive and stored uppercase."""
        s = LoggingSettings(levels={"asyncssh": "warning"})
        assert s.levels == {"asyncssh": "WARNING"}

    def test_invalid_level_rejected(self) -> None:
        """An unknown level name is rejected."""
        with pytest.raises(ValidationError):
            LoggingSettings(levels={"asyncssh": "LOUD"})

    def test_numeric_level_rejected(self) -> None:
        """Numeric levels are not supported."""
        with pytest.raises(ValidationError):
            LoggingSettings(levels={"asyncssh": 10})

    @pytest.mark.parametrize("name", ["", "root"])
    def test_root_logger_names_rejected(self, name: str) -> None:
        """Per-logger levels cannot override the configured root level."""
        with pytest.raises(ValidationError, match="empty logger name or 'root'"):
            LoggingSettings(levels={name: "DEBUG"})

    def test_json_env_form_preserves_key_case(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The JSON env form keeps logger names exactly as written."""
        monkeypatch.setenv("LOGGING__LEVELS", '{"Foo.Bar": "debug"}')
        s = Settings(_env_file=None)
        assert s.logging.levels == {"Foo.Bar": "DEBUG"}

    def test_nested_env_form_lowercases_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The nested env form lowercases logger names (documented pitfall)."""
        monkeypatch.setenv("LOGGING__LEVELS__Foo", "DEBUG")
        s = Settings(_env_file=None)
        assert s.logging.levels == {"foo": "DEBUG"}

    def test_subclass_default_survives_other_logging_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A LoggingSettings subclass default is kept when LOGGING__LEVEL is set."""
        monkeypatch.setenv("LOGGING__LEVEL", "DEBUG")
        s = _QuietSettings(_env_file=None)
        assert s.logging.level == "DEBUG"
        assert s.logging.levels == {"asyncssh": "WARNING"}

    def test_subclass_keeps_value_normalisation(self) -> None:
        """A subclass that redeclares levels still uppercases values."""
        s = _QuietLoggingSettings(levels={"bleak": "error"})
        assert s.levels == {"bleak": "ERROR"}
