"""MESH log event and summary calculations over parsed records."""

from collections import defaultdict
from datetime import datetime

from netconsole.models.mesh_log_models import (
    EVENT_ACTIVE_SWITCH,
    EVENT_MULTI_ACTIVE,
    EVENT_NO_ACTIVE,
    LINK_STATE_ACTIVE,
    ImportedLogFile,
    MeshAnalysisSummary,
    MeshLogRecord,
    MeshSwitchEvent,
    ParseIssue,
    format_mac_h3c,
    summarize_parse_issues,
)


def _timestamp_tag_sort_key(value: str | None) -> tuple[int, int | str]:
    text = str(value or "").strip()
    if text.isdigit():
        return (0, int(text))
    return (1, text)


def merge_and_deduplicate(records: list[MeshLogRecord]) -> tuple[list[MeshLogRecord], dict[str, int]]:
    seen: set[str] = set()
    merged: list[MeshLogRecord] = []
    duplicate_count_by_file: dict[str, int] = defaultdict(int)
    for record in sorted(
        records,
        key=lambda item: (
            item.source_label,
            item.sample_time,
            _timestamp_tag_sort_key(item.timestamp_tag),
            item.radio,
            item.peer_mac_normalized or item.peer_mac_raw,
            item.source_file,
            item.source_line_number,
        ),
    ):
        if record.duplicate_hash in seen:
            duplicate_count_by_file[record.source_file] += 1
            continue
        seen.add(record.duplicate_hash)
        merged.append(record)
    return merged, dict(duplicate_count_by_file)


def analyze_active_events(records: list[MeshLogRecord]) -> list[MeshSwitchEvent]:
    events: list[MeshSwitchEvent] = []
    by_sample: dict[tuple[str, int, datetime, str], list[MeshLogRecord]] = defaultdict(list)
    for record in records:
        by_sample[(record.source_label, record.radio, record.sample_time, record.timestamp_tag or "")].append(record)
    active_by_group: dict[tuple[str, int], list[tuple[datetime, str, MeshLogRecord | None]]] = defaultdict(list)
    for (source_label, radio, sample_time, timestamp_tag), rows in sorted(
        by_sample.items(),
        key=lambda item: (item[0][0], item[0][1], item[0][2], _timestamp_tag_sort_key(item[0][3])),
    ):
        active_rows = [row for row in rows if row.link_state == LINK_STATE_ACTIVE]
        if len(active_rows) == 1:
            active_by_group[(source_label, radio)].append((sample_time, timestamp_tag, active_rows[0]))
        elif len(active_rows) == 0:
            events.append(MeshSwitchEvent(EVENT_NO_ACTIVE, source_label, radio, current_sample_time=sample_time, source_file=rows[0].source_file, source_line_number=rows[0].source_line_number))
            active_by_group[(source_label, radio)].append((sample_time, timestamp_tag, None))
        else:
            events.append(MeshSwitchEvent(EVENT_MULTI_ACTIVE, source_label, radio, current_sample_time=sample_time, source_file=active_rows[0].source_file, source_line_number=active_rows[0].source_line_number))
            active_by_group[(source_label, radio)].append((sample_time, timestamp_tag, None))
    for (source_label, radio), samples in active_by_group.items():
        previous: tuple[datetime, MeshLogRecord] | None = None
        for sample_time, _timestamp_tag, active in sorted(samples, key=lambda item: (item[0], _timestamp_tag_sort_key(item[1]))):
            if active is None:
                previous = None
                continue
            if previous is not None and (previous[1].peer_mac_normalized or previous[1].peer_mac_raw) != (active.peer_mac_normalized or active.peer_mac_raw):
                events.append(make_switch_event(source_label, radio, previous[0], previous[1], sample_time, active))
            previous = (sample_time, active)
    return sorted(events, key=lambda item: (item.source_label, item.radio, item.current_sample_time or datetime.min, item.event_type))


def make_switch_event(source_label: str, radio: int, previous_time: datetime, previous: MeshLogRecord, current_time: datetime, current: MeshLogRecord) -> MeshSwitchEvent:
    observed = int((current_time - previous_time).total_seconds() * 1000)
    return MeshSwitchEvent(
        event_type=EVENT_ACTIVE_SWITCH,
        source_label=source_label,
        radio=radio,
        previous_sample_time=previous_time,
        current_sample_time=current_time,
        observed_window_ms=observed,
        from_peer_mac=format_mac_h3c(previous.peer_mac_normalized) if previous.peer_mac_normalized else previous.peer_mac_raw,
        to_peer_mac=format_mac_h3c(current.peer_mac_normalized) if current.peer_mac_normalized else current.peer_mac_raw,
        from_local_rssi=previous.metrics.get("local_rssi_db"),
        from_peer_rssi=previous.metrics.get("peer_rssi_db"),
        from_local_signal_dbm=previous.local_signal_dbm,
        from_peer_signal_dbm=previous.peer_signal_dbm,
        from_local_rate=previous.metrics.get("local_rate_raw"),
        from_peer_rate=previous.metrics.get("peer_rate_raw"),
        to_local_rssi=current.metrics.get("local_rssi_db"),
        to_peer_rssi=current.metrics.get("peer_rssi_db"),
        to_local_signal_dbm=current.local_signal_dbm,
        to_peer_signal_dbm=current.peer_signal_dbm,
        to_local_rate=current.metrics.get("local_rate_raw"),
        to_peer_rate=current.metrics.get("peer_rate_raw"),
        source_file=current.source_file,
        source_line_number=current.source_line_number,
    )


def build_summary(files: list[ImportedLogFile], records: list[MeshLogRecord], events: list[MeshSwitchEvent], issues: list[ParseIssue], raw_record_count: int) -> MeshAnalysisSummary:
    times = [record.sample_time for record in records]
    issue_counts = summarize_parse_issues(issues)
    return MeshAnalysisSummary(
        file_count=len(files),
        source_count=len({item.source_label for item in files}),
        start_time=min(times) if times else None,
        end_time=max(times) if times else None,
        sample_count=len({(record.source_label, record.radio, record.sample_time) for record in records}),
        record_count=len(records),
        radio_count=len({(record.source_label, record.radio) for record in records}),
        peer_count=len({record.peer_mac_normalized or record.peer_mac_raw for record in records}),
        active_switch_count=sum(1 for event in events if event.event_type == EVENT_ACTIVE_SWITCH),
        no_active_count=sum(1 for event in events if event.event_type == EVENT_NO_ACTIVE),
        multi_active_count=sum(1 for event in events if event.event_type == EVENT_MULTI_ACTIVE),
        info_count=issue_counts["info"],
        warning_count=issue_counts["warning"],
        error_count=issue_counts["error"],
        issue_count=issue_counts["total"],
        raw_record_count=raw_record_count,
        duplicate_record_count=max(raw_record_count - len(records), 0),
    )
