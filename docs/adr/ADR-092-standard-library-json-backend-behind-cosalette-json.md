---
status: Accepted
date: 2026-12-13
impact: moderate
tags: [serialization, security, dependencies, mqtt]
---

# ADR-092: Standard-Library JSON Backend Behind cosalette._json

## Status

Accepted **Date:** 2026-12-13 | Supersedes ADR-021

## Context

ADR-021 made orjson a hard dependency and routed all JSON through the private `cosalette._json` facade (`dumps`, `dumps_pretty`, `loads`, `JSONDecodeError`). The facade is used for MQTT state, error and heartbeat payloads, structured logs, persistence stores, and parsing inbound MQTT payloads and `.json` schema files.

In December 2026 orjson 3.13.0, the current release, was affected by PYSEC-2026-4403, 4404, 4405 and 4406, and no fixed release existed. Two of the flaws, a key-hash substitution in `loads` and heap overflows in compact `dumps`, are reachable through MQTT payloads that cosalette parses and publishes. The `security:audit` gate failed repository-wide (cos-eg82).

PR #603 replaced orjson with the standard library `json` module inside `cosalette._json`. It kept the wire contract the framework had with orjson and pinned it with contract tests in `packages/tests/unit/test_json.py`. This ADR records that decision.

## Decision

Use the standard library `json` module as the only JSON backend behind `cosalette._json`, because orjson had unpatched advisories that are reachable through MQTT payloads. Drop orjson as a dependency.

The facade keeps its API and the wire contract recorded in ADR-021. `dumps` returns a compact `str` with literal UTF-8. `dumps_pretty` uses a 2-space indent. NaN and Infinity are written as null. Dict keys must be exactly `str`. Integers must fit in 64 bits. `datetime`, `date`, `time`, `UUID`, `Enum`, tuples and dataclasses are serialised natively. The `default` hook is applied repeatedly, with a bound. Nesting is limited to 254 levels when encoding and 1024 when decoding. `loads` accepts `str` and bytes-like input, requires strict UTF-8, rejects lone surrogates, NaN and Infinity literals, and numbers that overflow a double, and raises `JSONDecodeError` for every rejected document. A normalisation pass in `_json.py` enforces this contract before the stdlib encoder runs, and decoder hooks enforce it on input.

`packages/tests/unit/test_json.py` pins the contract (`TestDumpsContract`, `TestLoadsContract`), so a future backend change must keep the same behaviour or change these tests on purpose.

## Decision Drivers

- orjson 3.13.0 had PYSEC-2026-4403..4406 with no fixed release
- The `loads` and compact `dumps` flaws are reachable through MQTT payloads
- Payloads, store files and error responses must keep their shape for existing consumers
- The single choke-point from ADR-021 makes a backend swap a one-module change
- Fewer compiled third-party dependencies in the security-sensitive input path

## Considered Options

### Option 1: Standard library json behind cosalette._json (chosen)

Replace orjson with `json` inside the facade. Keep the API and the wire contract, enforced by a normalisation pass and decoder hooks, and pin it with contract tests.

- *Advantages:* Removes the unpatched, reachable advisories; No third-party JSON dependency; security fixes come with CPython; Call sites and payload shapes stay as they were
- *Disadvantages:* Slower than orjson's compiled encoder and decoder, and the normalisation pass walks each payload once more; Decode error messages are the stdlib's (`Expecting value: ...`) instead of orjson's; Floats can be spelled differently (`2.5e-05` instead of `0.000025`); both parse to the same double

### Option 2: Keep orjson and accept the advisories

Stay on orjson 3.13.0 until a fixed release ships, and record an audit exception for PYSEC-2026-4403..4406.

- *Advantages:* No code change and no performance change
- *Disadvantages:* Leaves flaws reachable through MQTT payloads in every deployment; Needs an audit exception with no end date

### Option 3: Another third-party JSON library

Swap orjson for a different compiled library, such as ujson or msgspec, behind the same facade.

- *Advantages:* Keeps most of the compiled-library performance
- *Disadvantages:* Swaps one compiled parser on the input path for another; Each library has its own type mapping and error behaviour, so keeping the contract needs a compatibility layer as well

## Decision Matrix

| Criterion | Standard library json behind cosalette._json | Keep orjson and accept the advisories | Another third-party JSON library |
| --- | --- | --- | --- |
| Security exposure | 5 | 1 | 3 |
| Wire-contract preservation | 4 | 5 | 3 |
| Performance | 3 | 5 | 4 |
| Dependency footprint | 5 | 3 | 3 |

_Scale: 1 (poor) to 5 (excellent)_

## Consequences

### Positive

- The orjson advisories no longer apply, and `security:audit` passes without an exception
- cosalette has one fewer compiled runtime dependency, and JSON security fixes arrive with CPython updates
- MQTT payloads, store files and published error payloads keep their shape; `test_json.py` pins the contract
- Call sites are unchanged because the backend change stayed inside `cosalette._json`

### Negative

- Serialisation and parsing are slower than with orjson, and the normalisation pass adds a walk over each encoded payload
- Decode error text is the stdlib's (`Expecting value: line 1 column 1 (char 0)` style), so tests and docs that quote orjson's messages had to change
- Some floats are spelled differently in output (`2.5e-05` instead of `0.000025`); the values round-trip to the same double
- The contract that orjson provided is now cosalette's own code in `_json.py`, which the project must maintain

_2026-12-13_
