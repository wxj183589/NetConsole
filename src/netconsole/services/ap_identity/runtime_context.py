"""Versioned AP context cache owned by the Core service."""
from __future__ import annotations

import json
from contextlib import closing
from dataclasses import dataclass, replace
from threading import Condition, Thread
from time import monotonic
from types import MappingProxyType
from typing import Mapping

from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
from netconsole.models.ap_identity_index import ApIdentityMatch
from netconsole.services.ap_identity.normalizers import normalize_mac_key
from netconsole.services.ap_identity.query_service import load_site_contexts_from_identity


@dataclass(frozen=True)
class ApRuntimeContext:
    identity: ApIdentityMatch
    ap_uuid: str = ""
    ac_uuid: str = ""
    switch_uuid: str = ""
    switch_port: str = ""
    access_station: str = ""
    design_point_id: str = ""
    design_version_id: str = ""


@dataclass(frozen=True)
class ApRuntimeSnapshot:
    revision: int
    status: str
    contexts: Mapping[str, ApRuntimeContext]


class ApRuntimeContextService:
    def __init__(self, identity, load_contexts, *, resolve=None, max_entries: int = 8192):
        self.identity = identity
        self._load_contexts = load_contexts
        self._resolve = resolve or identity.resolve_peer_macs
        self._max_entries = max_entries
        self._closed = False
        self._condition = Condition()
        self._snapshot = ApRuntimeSnapshot(0, "loading", MappingProxyType({}))
        self._requested: dict[str, None] = {}
        self._pending: set[str] = set()
        self._loading: set[str] = set()
        self._epoch = 0
        self._next_refresh_at = 0.0
        self._last_source_token = None
        self._worker: Thread | None = None

    def lookup(self, macs) -> ApRuntimeSnapshot:
        keys = {key for value in macs if (key := normalize_mac_key(value))}
        return self._lookup_keys(keys)

    def lookup_exact(self, kind, values, *, ac_uuid="") -> ApRuntimeSnapshot:
        if kind not in {"serial", "ac_name", "ap_id"}:
            raise ValueError("unsupported identity key")
        ac_uuid = ac_uuid.strip() if kind == "ac_name" else ""
        if kind == "ac_name" and not ac_uuid:
            raise ValueError("ac_uuid is required for ac_name")
        keys = {}
        for value in values:
            normalized = fit_ap_serial_identity_key(value) if kind == "serial" else value.strip()
            if normalized:
                key = json.dumps([kind, ac_uuid, normalized], ensure_ascii=False)
                keys[key] = normalized
        snapshot = self._lookup_keys(set(keys))
        return replace(snapshot, contexts=MappingProxyType({
            keys[key]: context for key, context in snapshot.contexts.items()
        }))

    def _lookup_keys(self, keys) -> ApRuntimeSnapshot:
        with self._condition:
            for key in sorted(keys):
                self._requested.pop(key, None)
                self._requested[key] = None
            while len(self._requested) > self._max_entries:
                expired = next(iter(self._requested))
                del self._requested[expired]
                self._pending.discard(expired)
            if keys and monotonic() >= self._next_refresh_at:
                self._pending.update(self._requested)
                self._next_refresh_at = monotonic() + 5.0
            self._pending.update(keys.intersection(self._requested).difference(self._snapshot.contexts, self._loading))
            self._schedule()
            snapshot = self._snapshot
            missing = keys.difference(snapshot.contexts)
            status = "loading" if missing and snapshot.status == "ready" else snapshot.status
            return replace(snapshot, status=status, contexts=MappingProxyType({
                key: snapshot.contexts[key] for key in keys if key in snapshot.contexts
            }))

    def invalidate(self) -> None:
        with self._condition:
            self._epoch += 1
            self._snapshot = replace(self._snapshot, status="stale")
            self._pending.update(self._requested)
            self._schedule()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._pending.clear()
            self._condition.notify_all()

    def _schedule(self) -> None:
        if not self._closed and self._pending and self._worker is None:
            self._worker = Thread(target=self._load, daemon=True, name="ap-runtime-context")
            self._worker.start()

    def _load(self) -> None:
        while True:
            with self._condition:
                self._condition.wait(timeout=0.025)
                if self._closed or not self._pending:
                    self._worker = None
                    return
                keys, self._pending = sorted(self._pending), set()
                self._loading = set(keys)
                epoch = self._epoch
                cached = self._snapshot
            try:
                source_token = self._source_token()
                if source_token == self._last_source_token and cached.status == "ready":
                    keys = [key for key in keys if key not in cached.contexts]
                elif source_token != self._last_source_token:
                    # A new lookup can observe a design change before the timed refresh.
                    # Refresh every retained key before marking the new source token current.
                    with self._condition:
                        keys = sorted(self._requested)
                        self._loading = set(keys)
                if not keys:
                    with self._condition:
                        self._loading.clear()
                    continue
                macs = [key for key in keys if not key.startswith("[")]
                exact_keys = [key for key in keys if key.startswith("[")]
                batches = []
                if macs:
                    batches.append(self._resolve(macs))
                if exact_keys:
                    batches.append(self.identity.resolve_identity_keys(exact_keys))
                contexts = {}
                for batch in batches:
                    contexts.update(self._load_contexts(batch))
                if self._source_token() != source_token or any(
                    (batch.revision, batch.index_status) != (source_token[0], batches[0].index_status)
                    for batch in batches
                ):
                    with self._condition:
                        self._pending.update(keys)
                        self._loading.clear()
                    continue
            except Exception:
                with self._condition:
                    self._snapshot = replace(self._snapshot, status="stale")
                    self._last_source_token = None
                    self._loading.clear()
                    self._worker = None
                return
            with self._condition:
                self._loading.clear()
                if self._closed or self._epoch != epoch:
                    continue
                previous = self._snapshot
                retained = previous.contexts if previous.revision == source_token[0] else {}
                self._last_source_token = source_token
                self._snapshot = ApRuntimeSnapshot(
                    source_token[0], batches[0].index_status,
                    MappingProxyType({
                        key: value for key, value in {**retained, **contexts}.items()
                        if key in self._requested
                    }),
                )

    def _source_token(self):
        state = self.identity.revision_state()
        database = self.identity.repository.database
        with closing(database.connect_readonly()) as conn:
            context_revisions = tuple(conn.execute(
                "SELECT key, value FROM schema_metadata "
                "WHERE key IN ('base_data_revision', 'trackside_ap_lldp_revision') ORDER BY key"
            ))
            design_revision = conn.execute(
                "SELECT COUNT(*), MAX(updated_at) FROM rail_ap_design_association"
            ).fetchone() if _design_association_available(conn) else ()
        return state.revision, state.revision_token, tuple(map(tuple, context_revisions)), tuple(design_revision)


def _design_association_available(conn):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rail_ap_design_association'"
    ).fetchone() is not None


def load_site_contexts(identity, matches):
    return load_site_contexts_from_identity(identity, matches)
