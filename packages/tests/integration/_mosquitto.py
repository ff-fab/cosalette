"""Mosquitto test broker shared by the MQTT integration tests.

The broker config is copied into the created container before it starts,
never bind-mounted from the host.  A file in the container's own filesystem
is independent of host paths, ownership and user-namespace mapping, and
survives the ``kill`` + ``start`` cycle the reconnection tests use.

The broker also runs from a copy of the image's binary, not from
``/usr/sbin/mosquitto`` (cos-8nmq).  Ubuntu 26.04 hosts (the GitHub
``ubuntu-latest`` runners) ship an enforcing AppArmor profile, from the
``apparmor`` package, that attaches to the path ``/usr/sbin/mosquitto`` and
only lets the broker read ``/etc/mosquitto/*``.  Rootless Docker (the CI
devcontainer) cannot give containers an AppArmor profile of their own, so a
container that execs ``/usr/sbin/mosquitto`` falls under the host profile and
every config open fails with EACCES ("Unable to open config file").  A copy
at another path matches no profile and runs unconfined, like any other
process in the container.
"""

from __future__ import annotations

import socket
import time
from typing import Self, override

from docker.errors import APIError
from testcontainers.core.container import DockerContainer
from testcontainers.core.waiting_utils import wait_for_logs
from testcontainers.mqtt import MosquittoContainer

# Pinned by tag and digest; renovate.json tracks both (keep on one line).
MOSQUITTO_IMAGE = "eclipse-mosquitto:2.1.4-alpine@sha256:fa12172a051310efe5bcb7a6a11b77bd5faacb82cbacd7742aa758bf024fd8e4"  # noqa: E501

MOSQUITTO_CONF = b"""\
listener 1883
protocol mqtt
allow_anonymous true
log_dest stdout
log_type error
log_type warning
log_type notice
log_type information
log_timestamp_format %Y-%m-%d %H:%M:%S
persistence false
"""

_CONTAINER_CONFIG_PATH = "/mosquitto/config/mosquitto.conf"

IMAGE_BROKER_PATH = "/usr/sbin/mosquitto"
"""Where the image installs the broker; host AppArmor profiles attach here."""

BROKER_PATH = "/mosquitto/broker/mosquitto"
"""Where the broker runs from: a copy of :data:`IMAGE_BROKER_PATH`."""

# Copy the binary on every start (``cp`` replaces it after a ``kill`` +
# ``start`` cycle) and exec it, so the broker stays PID 1 and gets signals.
_ENTRYPOINT = [
    "/bin/sh",
    "-c",
    f"mkdir -p {BROKER_PATH.rsplit('/', 1)[0]}"
    f" && cp {IMAGE_BROKER_PATH} {BROKER_PATH}"
    f" && exec {BROKER_PATH} -c {_CONTAINER_CONFIG_PATH}",
]

_START_ATTEMPTS = 5
_RESTART_TIMEOUT = 10.0


def _is_port_conflict(error: APIError) -> bool:
    """Whether Docker failed to publish a host port that is already taken."""
    return "address already in use" in str(error)


def _find_free_port() -> int:
    """Return a host port that is free on all interfaces right now.

    Probes the wildcard address, as the published port binds it (rootless
    Docker's port manager listens on ``0.0.0.0``).  Another process can
    still take the port before Docker binds it, so callers retry on a
    port conflict.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        port = s.getsockname()[1]
        assert isinstance(port, int)
        return port


class MosquittoBroker(MosquittoContainer):
    """Mosquitto container with the test config copied in, not bind-mounted.

    The broker runs from :data:`BROKER_PATH`, out of reach of host AppArmor
    profiles that attach to :data:`IMAGE_BROKER_PATH` (see module docstring).

    Args:
        fixed_port: Publish the broker on a host port picked up front, so
            it survives a Docker ``kill`` + :meth:`restart` cycle
            (reconnection tests).  ``False`` lets Docker pick the port.
    """

    def __init__(self, *, fixed_port: bool = False) -> None:
        super().__init__(image=MOSQUITTO_IMAGE)
        self._fixed_port = fixed_port
        self._host_port: int | None = None

    @property
    def host_port(self) -> int:
        """The host port the broker's MQTT listener is published on."""
        return int(self.get_exposed_port(self.MQTT_PORT))

    @override
    def start(self, configfile: str | None = None) -> Self:
        """Start the broker with :data:`MOSQUITTO_CONF`.

        Replaces ``MosquittoContainer.start``, which always bind-mounts a
        host config file.  Its ``_wait`` is also bypassed: it picks the
        Mosquitto 1.x code path from the text after the last ``:`` in the
        image name, which for a digest-pinned image is the digest.

        With ``fixed_port``, a port taken between picking it and Docker
        publishing it fails the start; retry with a fresh port.
        """
        if configfile is not None:
            msg = "MosquittoBroker always uses MOSQUITTO_CONF"
            raise ValueError(msg)
        self.with_exposed_ports(self.MQTT_PORT)
        self.with_tmpfs_mount("/data")
        self.with_copy_into_container(MOSQUITTO_CONF, _CONTAINER_CONFIG_PATH)
        self.with_kwargs(entrypoint=_ENTRYPOINT)
        for attempt in range(1, _START_ATTEMPTS + 1):
            if self._fixed_port:
                self._host_port = _find_free_port()
            try:
                DockerContainer.start(self)
                break
            except APIError as e:
                if not (self._fixed_port and _is_port_conflict(e)):
                    raise
                if attempt == _START_ATTEMPTS:
                    raise
                self._remove_failed_container()
        self._wait_running()
        return self

    def restart(self) -> None:
        """Start the broker container again after a Docker ``kill``.

        The fixed host port is published again.  Retries while it is still
        taken, for example while the killed container's port is released.
        """
        container = self.get_wrapped_container()
        deadline = time.monotonic() + _RESTART_TIMEOUT
        while True:
            try:
                container.start()
                return
            except APIError as e:
                if not _is_port_conflict(e) or time.monotonic() >= deadline:
                    raise
                time.sleep(0.2)

    def _wait_running(self) -> None:
        wait_for_logs(self, r"mosquitto version \d+.\d+.\d+ running", timeout=30)

    def _remove_failed_container(self) -> None:
        container = self._container
        self._container = None
        if container is not None:
            container.remove(force=True)

    @override
    def _configure(self) -> None:
        super()._configure()
        if self._host_port is not None:
            self.with_bind_ports(self.MQTT_PORT, self._host_port)
