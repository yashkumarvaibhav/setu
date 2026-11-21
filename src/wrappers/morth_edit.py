"""MoRTH native editor: JSON documents under the source-local registry lock (SETU-0064).

The same route surface as the SQL editors (`wrappers.native_edit`), over a directory of
documents. Every write runs under `registry_lock`, the lock `POST /case` holds, and:

1. reads the current document and checks the expected projection hash AND the hash of
   the whole stored document (`expected_children_hash`), so a change to nested or
   unprojected content such as `evidence_bundle` is a conflict too;
2. validates the new document (shape, enums, dates, case business key);
3. writes and fsyncs a temporary file in the same collection directory, then renames it
   over (or links it into) place and fsyncs the directory; a delete unlinks;
4. appends one JSON line to `source_edit_audit.jsonl` and fsyncs it.

Data plus audit is **not** one atomic transaction. If step 4 fails after step 3, the
document has changed and has no audit entry; the caller is told `AUDIT_GAP` and nothing
retries. There is no write-ahead journal and no startup recovery.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from common.editing import AUDIT_GAP, RecordChange, RecordInsert, UndoChange
from common.query import Cell
from common.records import NativeRecord, content_hash
from sources.editor import Conflict
from sources.morth.schema import (
    CHALLAN,
    DATE_FIELD,
    ENFORCEMENT_CASE,
    KEY_FIELD,
    REFERENCES,
    REQUIRED_KEYS,
    SchemaError,
    document_id,
    validate,
)
from sources.morth.store import registry_lock

from .morth import PROJECTION, MorthSource, _at
from .source import SourceUnavailable

AUDIT_FILE = "source_edit_audit.jsonl"
EVIDENCE = "evidence_bundle"


class AuditGap(RuntimeError):
    """The document changed on disk but its audit line could not be appended."""


def _fsync_dir(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class MorthEditor:
    """Same public surface as `sources.editor.Editor`, for the document store."""

    source = "morth"

    def __init__(self, morth: MorthSource) -> None:
        self.morth = morth

    # ── store access ────────────────────────────────────────────────────────────

    def root(self) -> Path:
        return self.morth._require_store()

    @contextmanager
    def locked(self) -> Iterator[Path]:
        root = self.root()
        with registry_lock(root):
            yield root

    def migrate(self) -> None:
        """Nothing to create: the audit file appears with the first audited write."""

    def editable(self, relation: str) -> tuple[str, ...]:
        if relation not in PROJECTION:
            raise ValueError("Unknown native relation")
        names = tuple(PROJECTION[relation])
        return (*names, EVIDENCE) if relation == ENFORCEMENT_CASE else names

    def path(self, root: Path, relation: str, key: str) -> Path:
        try:
            doc_id = document_id(relation, {KEY_FIELD[relation]: key})
        except SchemaError as exc:
            raise KeyError("Native record not found") from exc
        return root / relation / f"{doc_id}.json"

    def document(self, root: Path, relation: str, key: str) -> dict[str, Any] | None:
        path = self.path(root, relation, key)
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        try:
            document = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SourceUnavailable("morth: document is not JSON; inspect the store") from exc
        if not isinstance(document, dict):
            raise SourceUnavailable("morth: document is not a JSON object; inspect the store")
        return document

    def record(self, relation: str, document: dict[str, Any]) -> NativeRecord:
        """Exactly the snapshot's projection, so cleansing and editor hashes agree."""
        values = {name: _at(document, p) for name, p in PROJECTION[relation].items()}
        key_field = KEY_FIELD[relation]
        return NativeRecord(
            source_id="morth",
            relation=relation,
            key={key_field: values[key_field]},
            values=values,
            content_hash=content_hash(values),
        )

    # ── reads ───────────────────────────────────────────────────────────────────

    def state(self, relation: str, key: str) -> dict[str, Any]:
        self.editable(relation)
        with self.locked() as root:
            document = self.document(root, relation, key)
        if document is None:
            raise KeyError("Native record not found")
        return {
            "record": self.record(relation, document).model_dump(mode="json"),
            "document": document,
            "children": [],
            # The hash pins the whole stored document. Deletion checks live references under lock.
            "children_hash": content_hash(document),
        }

    def schema(self) -> dict[str, Any]:
        """The descriptor plus the unprojected nested `evidence_bundle` object."""
        described: dict[str, Any] = self.morth.descriptor().model_dump(mode="json")
        for relation in described["relations"]:
            if relation["name"] == ENFORCEMENT_CASE:
                relation["attributes"].append(
                    {
                        "name": EVIDENCE,
                        "declared_type": "JSON",
                        "nullable": False,
                        "is_key": False,
                        "document_path": EVIDENCE,
                        "description": "Nested JSON object; must stay an object.",
                    }
                )
        described["document_store"] = True
        return described

    def _entries(self, root: Path) -> list[dict[str, Any]]:
        path = root / AUDIT_FILE
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        try:
            return [json.loads(line) for line in lines if line.strip()]
        except json.JSONDecodeError as exc:
            raise SourceUnavailable("morth: audit file unreadable; inspect the store") from exc

    def history(self, relation: str, key: str) -> list[dict[str, Any]]:
        self.editable(relation)
        with self.locked() as root:
            entries = self._entries(root)
        return [
            e
            for e in reversed(entries)
            if any(
                loc and loc["relation"] == relation and str(next(iter(loc["key"].values()))) == key
                for loc in (e["old_locator"], e["new_locator"])
            )
        ]

    def all_history(self, limit: int = 200) -> list[dict[str, Any]]:
        with self.locked() as root:
            return list(reversed(self._entries(root)))[: int(limit)]

    def audit(self, ref: int) -> dict[str, Any]:
        with self.locked() as root:
            return self._entry(root, ref)

    def _entry(self, root: Path, ref: int) -> dict[str, Any]:
        for entry in self._entries(root):
            if entry["audit_ref"] == ref:
                return entry
        raise KeyError("Audit entry not found")

    # ── validation ──────────────────────────────────────────────────────────────

    def build(
        self, relation: str, base: dict[str, Any] | None, values: dict[str, Cell]
    ) -> dict[str, Any]:
        allowed = self.editable(relation)
        if values.keys() - set(allowed):
            raise ValueError("Unknown native field")
        document: dict[str, Any] = copy.deepcopy(base) if base is not None else {}
        for name, value in values.items():
            if name == EVIDENCE:
                if not isinstance(value, str):
                    raise ValueError("evidence_bundle requires a JSON object")
                try:
                    parsed = json.loads(value)
                except json.JSONDecodeError as exc:
                    raise ValueError("evidence_bundle requires a JSON object") from exc
                if not isinstance(parsed, dict):
                    raise ValueError("evidence_bundle requires a JSON object")
                document[EVIDENCE] = parsed
                continue
            if name == "amount_inr" and value is not None:
                value = self.amount(value)
            path = PROJECTION[relation][name]
            target = document
            for step in path[:-1]:
                nested = target.get(step)
                if not isinstance(nested, dict):
                    nested = {}
                    target[step] = nested
                target = nested
            target[path[-1]] = value
        for name in REQUIRED_KEYS[relation]:
            if name not in document:
                raise ValueError(f"{name} is required")
        self.check(relation, document)
        return document

    @staticmethod
    def amount(value: Cell) -> int | float:
        if isinstance(value, bool) or not isinstance(value, int | float | str):
            raise ValueError("amount_inr requires a number")
        try:
            number = Decimal(str(value).strip())
        except InvalidOperation as exc:
            raise ValueError("amount_inr requires a number") from exc
        if not number.is_finite():
            raise ValueError("amount_inr requires a finite number")
        return int(number) if number == number.to_integral_value() else float(number)

    @staticmethod
    def check(relation: str, document: dict[str, Any]) -> None:
        """`§4.5` shape. `/case` may store a single-word name with an empty surname."""
        probe = document
        reported = document.get("reported_by")
        if (
            relation == ENFORCEMENT_CASE
            and isinstance(reported, dict)
            and reported.get("last_name") == ""
        ):
            probe = dict(document, reported_by=dict(reported, last_name="-"))
        try:
            validate(relation, probe)
            document_id(relation, document)
        except SchemaError as exc:
            raise ValueError(str(exc)) from exc
        if relation == CHALLAN and isinstance(document.get("amount_inr"), bool):
            raise ValueError("amount_inr requires a number")
        if not isinstance(document[DATE_FIELD[relation]], str):
            raise ValueError("date requires DD/MM/YYYY text")

    def business_key(self, root: Path, relation: str, document: dict[str, Any]) -> None:
        """`POST /case` is idempotent on (vehicle_id, category, sighting_window)."""
        if relation != ENFORCEMENT_CASE:
            return
        window = document.get(EVIDENCE, {}).get("sighting_window")
        if window is None:
            return
        for path in sorted((root / ENFORCEMENT_CASE).glob("*.json")):
            other = json.loads(path.read_text(encoding="utf-8"))
            if (
                isinstance(other, dict)
                and other.get("case_ref") != document["case_ref"]
                and other.get("vehicle_id") == document["vehicle_id"]
                and other.get("category") == document["category"]
                and isinstance(other.get(EVIDENCE), dict)
                and other[EVIDENCE].get("sighting_window") == window
            ):
                raise Conflict(
                    "Business key (vehicle_id, category, sighting_window) is already "
                    f"filed as {other['case_ref']}; reload before saving"
                )

    def _require_parents(self, root: Path, relation: str, document: dict[str, Any]) -> None:
        for field, parent in REFERENCES.get(relation, {}).items():
            key = document[field]
            referenced = self.document(root, parent, key)
            if referenced is None or referenced.get(KEY_FIELD[parent]) != key:
                raise Conflict(f"{relation}.{field} refers to a missing {parent}; reload the store")

    def _require_no_dependents(self, relation: str, key: str) -> None:
        for child, references in REFERENCES.items():
            fields = [field for field, parent in references.items() if parent == relation]
            if fields and any(
                doc.get(field) == key for doc in self.morth._documents(child) for field in fields
            ):
                raise Conflict(f"Delete dependent {child} records first")

    # ── file mechanics ──────────────────────────────────────────────────────────

    def _publish(self, path: Path, document: dict[str, Any], *, replace: bool) -> None:
        path.parent.mkdir(exist_ok=True)
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=".edit-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(document, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            if replace:
                os.replace(name, path)
            else:
                # Never overwrite a document another writer created meanwhile.
                try:
                    os.link(name, path)
                except FileExistsError as exc:
                    raise Conflict("Record already exists; reload before inserting") from exc
            _fsync_dir(path.parent)
        finally:
            Path(name).unlink(missing_ok=True)

    def _unlink(self, path: Path) -> None:
        path.unlink()
        _fsync_dir(path.parent)

    def _append(self, root: Path, entry: dict[str, Any]) -> int:
        entries = self._entries(root)
        ref = max((e["audit_ref"] for e in entries), default=0) + 1
        line = json.dumps(dict(entry, audit_ref=ref, audit_store=AUDIT_FILE), sort_keys=True)
        with (root / AUDIT_FILE).open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return ref

    def _audit(self, root: Path, entry: dict[str, Any]) -> int:
        try:
            return self._append(root, entry)
        except Exception as exc:
            raise AuditGap(AUDIT_GAP) from exc

    # ── writes ──────────────────────────────────────────────────────────────────

    def mutate(
        self, relation: str, key: Any, body: RecordInsert | RecordChange, action: str
    ) -> dict[str, Any]:
        self.editable(relation)
        key_field = KEY_FIELD[relation]
        if action == "delete" and body.values:
            raise ValueError("Delete does not accept after-values")
        if action == "insert":
            key = body.values.get(key_field)
            if not isinstance(key, str):
                raise ValueError(f"{key_field} is required")
            try:
                document_id(relation, {key_field: key})
            except SchemaError as exc:
                raise ValueError(str(exc)) from exc
        elif key_field in body.values and body.values[key_field] != key:
            raise ValueError(f"{key_field} is immutable; delete and reinsert explicitly")
        with self.locked() as root:
            path = self.path(root, relation, str(key))
            before = self.document(root, relation, str(key))
            if action == "insert":
                if before is not None:
                    raise Conflict("Record already exists; reload before inserting")
            else:
                assert isinstance(body, RecordChange)
                if (
                    before is None
                    or self.record(relation, before).content_hash != body.expected_hash
                    or content_hash(before) != body.expected_children_hash
                ):
                    raise Conflict("Record changed; reload before saving")
            after = None if action == "delete" else self.build(relation, before, body.values)
            if after is not None:
                self._require_parents(root, relation, after)
                self.business_key(root, relation, after)
                self._publish(path, after, replace=before is not None)
            else:
                self._require_no_dependents(relation, str(key))
                self._unlink(path)
            entry = self.entry(relation, before, after, action, body)
            ref = self._audit(root, entry)
        return {
            "record": None
            if after is None
            else self.record(relation, after).model_dump(mode="json"),
            "audit_ref": ref,
        }

    def entry(
        self,
        relation: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        action: str,
        body: RecordInsert | RecordChange,
    ) -> dict[str, Any]:
        metadata = body.model_dump(
            include={
                "actor",
                "reason",
                "evidence",
                "config_version",
                "rule_version",
                "dictionary_version",
            }
        )
        return dict(self._images(relation, before, after), action=action, **metadata)

    def _images(
        self, relation: str, before: dict[str, Any] | None, after: dict[str, Any] | None
    ) -> dict[str, Any]:
        def locator(document: dict[str, Any] | None) -> Any:
            if document is None:
                return None
            return {"source_id": "morth", "relation": relation, "key": self.record(
                relation, document).key}

        return {
            "old_locator": locator(before),
            "new_locator": locator(after),
            "before": None if before is None else self.record(relation, before).values,
            "after": None if after is None else self.record(relation, after).values,
            "document_before": before,
            "document_after": after,
            "before_hash": None if before is None else content_hash(before),
            "after_hash": None if after is None else content_hash(after),
            "children_before": [],
            "children_after": [],
            "at": datetime.now(UTC).isoformat(),
        }

    def undo(self, ref: int, body: UndoChange) -> dict[str, Any]:
        with self.locked() as root:
            entry = self._entry(root, ref)
            if any(e.get("inverse_of") == ref for e in self._entries(root)):
                raise Conflict("Undo conflict: record changed")
            loc = entry["new_locator"] or entry["old_locator"]
            relation = loc["relation"]
            key = str(next(iter(loc["key"].values())))
            path = self.path(root, relation, key)
            current = self.document(root, relation, key)
            if (None if current is None else content_hash(current)) != entry["after_hash"]:
                raise Conflict("Undo conflict: record changed")
            restored = entry["document_before"]
            if restored is not None:
                self.check(relation, restored)
                self._require_parents(root, relation, restored)
                self.business_key(root, relation, restored)
                self._publish(path, restored, replace=current is not None)
            elif current is not None:
                self._require_no_dependents(relation, key)
                self._unlink(path)
            inverse = dict(
                self._images(relation, current, restored),
                action="undo",
                inverse_of=ref,
                actor=body.actor,
                reason=body.reason,
                evidence=entry["evidence"],
                config_version=entry["config_version"],
                rule_version=entry.get("rule_version"),
                dictionary_version=entry.get("dictionary_version"),
            )
            inverse_ref = self._audit(root, inverse)
        return {
            "record": None
            if restored is None
            else self.record(relation, restored).model_dump(mode="json"),
            "audit_ref": inverse_ref,
            "inverse_of": ref,
        }
