"""B03 bounded, mock-only H3C trackside collection/parse acceptance slice."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from netconsole.core.v2_identity_contract import MAX_SAFE_INTEGER, TargetRole
from netconsole.services.v2_raw_response_store import (
    COMMANDS,
    DurableResponse,
    TestRawResponseStore,
    require_test_runtime,
    test_temp_parent,
)


@dataclass(frozen=True, slots=True)
class StepOutcome:
    sequence: int
    selector: str
    state: str
    issue: str | None = None


def run_h3c_response_pilot(
    store: TestRawResponseStore,
    *,
    first_sequence: int,
    mock_execute: Callable[[str], str],
    parse: Callable[[DurableResponse], None],
    role: TargetRole,
) -> tuple[StepOutcome, ...]:
    """Run the three trackside observation commands against a supplied TEST fake.

    The callable returns the adapter's decoded response text, not a live transport.
    Parsing receives only durable responses. A failed step is explicit in this
    result, not an observation invented from a missing receipt.
    """
    require_test_runtime()
    if (
        type(first_sequence) is not int
        or not (1 <= first_sequence <= MAX_SAFE_INTEGER - len(COMMANDS) + 1)
        or type(role) is not TargetRole
    ):
        raise ValueError("invalid TEST sequence window or target role")
    durable = []
    halted = None
    for offset, (selector, command) in enumerate(COMMANDS):
        sequence = first_sequence + offset
        try:
            text = mock_execute(command)
        except Exception:
            halted = StepOutcome(sequence, selector, "NOT_RECEIVED", "COMMAND_FAILED")
            break
        try:
            receipt, _ = store.commit(sequence, selector, text, role=role)
        except OSError:
            halted = StepOutcome(sequence, selector, "RECEIVED", "DURABILITY_UNCONFIRMED")
            break
        durable.append(receipt)

    results = []
    for response in durable:
        key = response.observation.key
        try:
            parse(response)
        except Exception:
            results.append(StepOutcome(key.sequence, response.selector, "DURABLE", "PARSE_FAILED"))
        else:
            results.append(StepOutcome(key.sequence, response.selector, "PARSED"))
    if halted is not None:
        results.append(halted)
    return tuple(results)


def _demo() -> int:
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from netconsole.core.v2_identity_contract import StreamKey
    from netconsole.parsers.h3c.interface_parser import parse_interfaces
    from netconsole.parsers.h3c.transceiver_parser import parse_transceiver_diagnosis

    temp_parent = test_temp_parent()
    payloads = {
        COMMANDS[0][1]: (
            "Brief information on interfaces in bridge mode:\r\n"
            "GE1/0/1 UP 1G F A 1 TEST\r\n"
        ),
        COMMANDS[1][1]: (
            "GigabitEthernet1/0/1 transceiver diagnostic information:\r\n"
            "RX Power: -3.2 dBm\r\n"
        ),
    }

    def fake(command):
        if command not in payloads:
            raise TimeoutError("simulated third command")
        return payloads[command]

    def parse(response):
        parser = {
            "interfaces": parse_interfaces,
            "optical": parse_transceiver_diagnosis,
        }[response.selector]
        if len(parser(response.response_text)) != 1:
            raise ValueError("the mock response must produce one fact")

    stream = StreamKey(*(f"00000000-0000-4000-8000-{n:012x}" for n in range(1, 5)))
    with TemporaryDirectory(prefix="netconsole-v2b-b03-", dir=temp_parent) as path:
        store = TestRawResponseStore(Path(path), stream=stream)
        result = run_h3c_response_pilot(
            store, first_sequence=1, mock_execute=fake, parse=parse, role=TargetRole.UNKNOWN
        )
        for step in result:
            print(step.sequence, step.selector, step.state, step.issue or "")
        if not all(store.read(sequence) is not None for sequence in (1, 2)):
            return 1
        return int(tuple(step.state for step in result) != ("PARSED", "PARSED", "NOT_RECEIVED"))


if __name__ == "__main__":
    raise SystemExit(_demo())
