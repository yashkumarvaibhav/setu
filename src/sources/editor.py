"""Bounded native CRUD over ONE owning connection. No cross-source connection or replay.

The adapter uses allow-listed descriptor identifiers and parameterised values. SQL locks
cover the source's small table set, including gaps, so direct writers cannot change an
absence/child set between validation and commit. SQLite uses BEGIN IMMEDIATE.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from common.descriptor import SourceDescriptor
from common.editing import RecordChange, RecordInsert, UndoChange
from common.query import Cell
from common.records import NativeRecord, content_hash


class AuditFailure(RuntimeError):
    pass


class Conflict(ValueError):
    pass


def cell(value: Any) -> Cell:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)


class Editor:
    def __init__(
        self,
        descriptor: SourceDescriptor,
        connect: Callable[[], Any],
        dialect: str,
        image: Callable[[Any, int, str], None] | None = None,
    ) -> None:
        self.source = descriptor.source_id
        self.relations = {r.name: r for r in descriptor.relations}
        self.connect, self.dialect, self.image = connect, dialect, image
        self.ph = "?" if dialect == "sqlite" else "%s"

    def spec(self, relation: str) -> Any:
        if relation not in self.relations:
            raise ValueError("Unknown native relation")
        return self.relations[relation]

    def execute(self, conn: Any, sql: str, params: tuple[Any, ...] = ()) -> Any:
        cur = conn.cursor()
        cur.execute(sql, params)
        return cur

    def migrate(self) -> None:
        identity = {
            "sqlite": "INTEGER PRIMARY KEY",
            "pg": "BIGSERIAL PRIMARY KEY",
            "maria": "BIGINT AUTO_INCREMENT PRIMARY KEY",
        }[self.dialect]
        text_type = "LONGTEXT" if self.dialect == "maria" else "TEXT"
        with self.transaction(write=True) as conn:
            self.execute(
                conn,
                f"""CREATE TABLE IF NOT EXISTS source_edit_audit (
                audit_ref {identity}, entry_json {text_type} NOT NULL)""",
            ).close()

    @contextmanager
    def transaction(self, *, write: bool = False) -> Any:
        conn = self.connect()
        try:
            if self.dialect == "sqlite":
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            elif self.dialect == "maria":
                self.execute(conn, "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ").close()
                conn.begin()
            if write and self.dialect == "pg":
                self.execute(
                    conn,
                    "LOCK TABLE "
                    + ", ".join(sorted(self.relations))
                    + " IN SHARE ROW EXCLUSIVE MODE",
                ).close()
            elif write and self.dialect == "maria":
                # InnoDB next-key locks include empty PK ranges and insertion gaps.
                for name in sorted(self.relations):
                    key = self.spec(name).primary_key[0]
                    cur = self.execute(conn, f"SELECT {key} FROM {name} ORDER BY {key} FOR UPDATE")
                    cur.fetchall()
                    cur.close()
            elif not write and self.dialect == "pg":
                self.execute(
                    conn, "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
                ).close()
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def row(self, conn: Any, relation: str, key: Any) -> NativeRecord | None:
        spec = self.spec(relation)
        pk = spec.primary_key[0]
        cols = ", ".join(a.name for a in spec.attributes)
        cur = self.execute(conn, f"SELECT {cols} FROM {relation} WHERE {pk}={self.ph}", (key,))
        row = cur.fetchone()
        cur.close()
        if row is None:
            return None
        values = {a.name: cell(row[a.name]) for a in spec.attributes}
        return NativeRecord(
            source_id=self.source,
            relation=relation,
            key={pk: values[pk]},
            values=values,
            content_hash=content_hash(values),
        )

    def children(self, conn: Any, relation: str, key: Any) -> list[dict[str, Any]]:
        """Every dependent row, nearest first: children, then their children, and so on.

        The order is the *restore* order (a parent before what references it). Deleting walks
        it backwards, so a row is never removed while something still points at it — a Part C
        extension table can sit two levels below the row being edited (a violation notice under
        a speed violation under a plate read).
        """
        result: list[dict[str, Any]] = []
        seen: set[tuple[str, Any]] = set()
        frontier = [(relation, key)]
        while frontier:
            following: list[tuple[str, Any]] = []
            for parent, parent_key in frontier:
                for name, spec in sorted(self.relations.items()):
                    for attr in spec.attributes:
                        if attr.references and attr.references.relation == parent:
                            pk = spec.primary_key[0]
                            cur = self.execute(
                                conn,
                                f"SELECT {pk} FROM {name} WHERE {attr.name}={self.ph} "
                                f"ORDER BY {pk}",
                                (parent_key,),
                            )
                            keys = [r[pk] for r in cur.fetchall()]
                            cur.close()
                            for child_key in keys:
                                if (name, child_key) in seen:
                                    continue
                                seen.add((name, child_key))
                                row = self.row(conn, name, child_key)
                                assert row is not None
                                result.append(row.model_dump(mode="json"))
                                following.append((name, child_key))
            frontier = following
        return result

    def state(self, relation: str, key: Any) -> dict[str, Any]:
        with self.transaction() as conn:
            row = self.row(conn, relation, key)
            if row is None:
                raise KeyError("Native record not found")
            children = self.children(conn, relation, key)
            return {
                "record": row.model_dump(mode="json"),
                "children": children,
                "children_hash": content_hash(children),
            }

    def validate(self, relation: str, values: dict[str, Cell], *, insert: bool) -> dict[str, Any]:
        spec = self.spec(relation)
        attrs = {a.name: a for a in spec.attributes}
        if values.keys() - attrs.keys():
            raise ValueError("Unknown native field")
        result: dict[str, Any] = {}
        for name, a in attrs.items():
            if name not in values and not insert:
                continue
            v: Any = values.get(name)
            if v is None:
                if not a.nullable:
                    raise ValueError(f"{name} is required")
            elif a.declared_type == "INTEGER":
                limit = 63 if self.source == "anpr" else 31
                if type(v) is not int or not -(2**limit) <= v < 2**limit:
                    raise ValueError(f"{name} requires a native integer")
            elif a.declared_type == "BOOLEAN":
                if type(v) is not bool:
                    raise ValueError(f"{name} requires true or false")
            elif a.declared_type == "FLOAT":
                if type(v) not in (float, int) or not math.isfinite(float(v)):
                    raise ValueError(f"{name} requires a finite number")
            elif a.declared_type == "DECIMAL":
                try:
                    d = Decimal(str(v))
                    limit = 10 if name == "claim_amount_inr" else 8
                    if not d.is_finite() or d != d.quantize(Decimal("0.01")) or abs(d) >= 10**limit:
                        raise ValueError()
                except (InvalidOperation, ValueError, TypeError) as exc:
                    raise ValueError(
                        f"{name} requires native money with at most two decimals"
                    ) from exc
                v = str(d)
            elif a.declared_type == "DATE":
                try:
                    v = date.fromisoformat(str(v))
                except ValueError as exc:
                    raise ValueError(f"{name} requires YYYY-MM-DD") from exc
            elif not isinstance(v, str):
                raise ValueError(f"{name} requires text")
            result[name] = v
        if self.source == "insurance":
            lengths = {
                "insurer_code": 8,
                "insurer_name": 80,
                "irdai_licence": 20,
                "policy_no": 24,
                "cover_type": 13,
                "start_dt": 10,
                "end_dt": 10,
                "pol_status": 12,
                "claim_id": 20,
                "claim_dt": 10,
                "claim_status": 12,
            }
            for name, maximum in lengths.items():
                if isinstance(result.get(name), str) and len(result[name]) > maximum:
                    raise ValueError(f"{name} exceeds native length {maximum}")
            if result.get("cover_type") not in {None, "COMPREHENSIVE", "THIRD_PARTY", "OWN_DAMAGE"}:
                raise ValueError("cover_type requires COMPREHENSIVE, THIRD_PARTY or OWN_DAMAGE")
        if self.source == "anpr":
            if "image_ref" in values and values["image_ref"] is not None:
                raise ValueError("image_ref is immutable source-owned evidence")
            result.pop("image_ref", None)
        return result

    def history(self, relation: str, key: Any) -> list[dict[str, Any]]:
        self.spec(relation)
        with self.transaction() as conn:
            cur = self.execute(
                conn, "SELECT audit_ref, entry_json FROM source_edit_audit ORDER BY audit_ref DESC"
            )
            entries = []
            for row in cur.fetchall():
                entry = json.loads(row["entry_json"])
                if any(
                    loc
                    and loc["relation"] == relation
                    and str(next(iter(loc["key"].values()))) == str(key)
                    for loc in (entry["old_locator"], entry["new_locator"])
                ):
                    entries.append(
                        dict(entry, audit_ref=row["audit_ref"], audit_store="source_edit_audit")
                    )
            cur.close()
            return entries

    def mutate(
        self, relation: str, key: Any, body: RecordInsert | RecordChange, action: str
    ) -> dict[str, Any]:
        spec = self.spec(relation)
        pk = spec.primary_key[0]
        insert = action == "insert"
        values = self.validate(relation, body.values, insert=insert)
        if action == "delete" and values:
            raise ValueError("Delete does not accept after-values")
        if insert:
            key = values[pk]
        elif spec.attributes[0].declared_type == "INTEGER":
            key = int(key)
        with self.transaction(write=True) as conn:
            before = self.row(conn, relation, key)
            children = self.children(conn, relation, key)
            image_before = None
            if self.source == "anpr" and relation == "plate_reads":
                cur = self.execute(conn, "SELECT * FROM anpr_images WHERE read_id=?", (key,))
                meta = cur.fetchone()
                image_before = dict(meta) if meta else None
                cur.close()
            if insert:
                if before is not None:
                    raise Conflict("Record already exists; reload before inserting")
            else:
                assert isinstance(body, RecordChange)
                if (
                    before is None
                    or before.content_hash != body.expected_hash
                    or content_hash(children) != body.expected_children_hash
                ):
                    raise Conflict("Record changed; reload before saving")
            if before is not None:
                # Compare against the owning engine's returned native locator, not a
                # case-equivalent URL spelling (MariaDB uses a native CI collation).
                key = before.key[pk]
            new_key = values.get(pk, key)
            rename = not insert and new_key != key
            if rename and not (self.source == "rto" and relation == "registration"):
                raise ValueError(f"{pk} is immutable; delete dependent rows before reinserting")
            if rename and self.row(conn, relation, new_key) is not None:
                raise Conflict("Target key already exists; reload before saving")
            cascade = (self.source, relation) in {
                ("anpr", "plate_reads"),
                ("rto", "registration"),
                ("insurance", "policy"),
            }
            if action == "delete" and children and not cascade:
                names = ", ".join(sorted({r["relation"] for r in children}))
                raise ValueError(f"Delete dependent {names} records first")
            if insert:
                cols = ", ".join(values)
                placeholders = ", ".join([self.ph] * len(values))
                self.execute(
                    conn,
                    f"INSERT INTO {relation} ({cols}) VALUES ({placeholders})",
                    tuple(values.values()),
                ).close()
                assert isinstance(body, RecordInsert)
                if body.synthetic_image_plate:
                    if not self.image or relation != "plate_reads":
                        raise ValueError("Synthetic image creation requires an ANPR read")
                    self.image(conn, int(key), body.synthetic_image_plate)
            elif action == "delete":
                for child in reversed(children):
                    name = child["relation"]
                    child_pk = self.spec(name).primary_key[0]
                    self.execute(
                        conn,
                        f"DELETE FROM {name} WHERE {child_pk}={self.ph}",
                        (child["key"][child_pk],),
                    ).close()
                self.execute(conn, f"DELETE FROM {relation} WHERE {pk}={self.ph}", (key,)).close()
            elif values:
                if rename:
                    self.execute(conn, "SET CONSTRAINTS ALL DEFERRED").close()
                assignments = ", ".join(f"{name}={self.ph}" for name in values)
                self.execute(
                    conn,
                    f"UPDATE {relation} SET {assignments} WHERE {pk}={self.ph}",
                    (*values.values(), key),
                ).close()
                if rename:
                    for child in children:
                        name = child["relation"]
                        self.execute(
                            conn,
                            f"UPDATE {name} SET registration_mark={self.ph} "
                            f"WHERE registration_mark={self.ph}",
                            (new_key, key),
                        ).close()
            after = None if action == "delete" else self.row(conn, relation, new_key)
            children_after = [] if after is None else self.children(conn, relation, new_key)

            def locator(row: NativeRecord | None) -> Any:
                return (
                    None
                    if row is None
                    else {"source_id": self.source, "relation": relation, "key": row.key}
                )

            image_after = None
            if self.source == "anpr" and relation == "plate_reads" and after is not None:
                cur = self.execute(conn, "SELECT * FROM anpr_images WHERE read_id=?", (new_key,))
                meta = cur.fetchone()
                image_after = dict(meta) if meta else None
                cur.close()
            entry = dict(
                image_before=image_before,
                image_after=image_after,
                old_locator=locator(before),
                new_locator=locator(after),
                before=None if before is None else before.values,
                after=None if after is None else after.values,
                children_before=children,
                children_after=children_after,
                action=action,
                at=datetime.now(UTC).isoformat(),
                **body.model_dump(
                    include={
                        "actor",
                        "reason",
                        "evidence",
                        "config_version",
                        "rule_version",
                        "dictionary_version",
                    }
                ),
            )
            sql = f"INSERT INTO source_edit_audit(entry_json) VALUES ({self.ph})"
            if self.dialect == "pg":
                sql += " RETURNING audit_ref"
            try:
                cur = self.execute(conn, sql, (json.dumps(entry, sort_keys=True),))
            except Exception as exc:
                raise AuditFailure("Source audit failed; data rolled back") from exc
            ref = cur.fetchone()["audit_ref"] if self.dialect == "pg" else cur.lastrowid
            cur.close()
            return {
                "record": None if after is None else after.model_dump(mode="json"),
                "audit_ref": ref,
            }

    def audit_entry(self, conn: Any, ref: int) -> dict[str, Any]:
        cur = self.execute(
            conn, f"SELECT entry_json FROM source_edit_audit WHERE audit_ref={self.ph}", (ref,)
        )
        row = cur.fetchone()
        cur.close()
        if row is None:
            raise KeyError("Audit entry not found")
        return dict(json.loads(row["entry_json"]), audit_ref=ref, audit_store="source_edit_audit")

    def audit(self, ref: int) -> dict[str, Any]:
        with self.transaction() as conn:
            return self.audit_entry(conn, ref)

    def all_history(self, limit: int = 200) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            cur = self.execute(
                conn,
                "SELECT audit_ref, entry_json FROM source_edit_audit "
                f"ORDER BY audit_ref DESC LIMIT {int(limit)}",
            )
            entries = [
                dict(
                    json.loads(r["entry_json"]),
                    audit_ref=r["audit_ref"],
                    audit_store="source_edit_audit",
                )
                for r in cur.fetchall()
            ]
            cur.close()
            return entries

    def image_state(self, conn: Any, relation: str, key: Any) -> Any:
        if self.source != "anpr" or relation != "plate_reads":
            return None
        cur = self.execute(conn, "SELECT * FROM anpr_images WHERE read_id=?", (key,))
        row = cur.fetchone()
        cur.close()
        return dict(row) if row else None

    def undo(self, ref: int, body: UndoChange) -> dict[str, Any]:
        with self.transaction(write=True) as conn:
            entry = self.audit_entry(conn, ref)
            loc = entry["new_locator"] or entry["old_locator"]
            relation = loc["relation"]
            pk = self.spec(relation).primary_key[0]
            key = loc["key"][pk]
            row = self.row(conn, relation, key)
            children = self.children(conn, relation, key)
            image = self.image_state(conn, relation, key)
            cur = self.execute(conn, "SELECT entry_json FROM source_edit_audit")
            already = any(
                json.loads(r["entry_json"]).get("inverse_of") == ref for r in cur.fetchall()
            )
            cur.close()
            if (
                already
                or (row.values if row else None) != entry["after"]
                or children != entry["children_after"]
                or image != entry.get("image_after")
            ):
                raise Conflict("Undo conflict: record changed")
            before = entry["before"]
            oldkey = entry["old_locator"]["key"][pk] if before is not None else None
            if (
                before is not None
                and (row is None or oldkey != key)
                and self.row(conn, relation, oldkey) is not None
            ):
                raise Conflict("Undo conflict: old key is occupied")

            # All dependent rows were compared above under the same owning write lock.
            # Delete/reinsert restores native values including a renamed parent's children.
            def remove(name: str, rowkey: Any) -> None:
                native_pk = self.spec(name).primary_key[0]
                self.execute(
                    conn, f"DELETE FROM {name} WHERE {native_pk}={self.ph}", (rowkey,)
                ).close()

            def restore(name: str, values: dict[str, Any]) -> None:
                cols = ", ".join(values)
                placeholders = ", ".join([self.ph] * len(values))
                self.execute(
                    conn,
                    f"INSERT INTO {name} ({cols}) VALUES ({placeholders})",
                    tuple(values.values()),
                ).close()

            for child in reversed(children):
                remove(child["relation"], next(iter(child["key"].values())))
            if row is not None:
                remove(relation, key)
            if before is not None:
                restore(relation, before)
                for child in entry["children_before"]:
                    name = child["relation"]
                    ck = next(iter(child["key"].values()))
                    if self.row(conn, name, ck) is not None:
                        raise Conflict("Undo conflict: child key is occupied")
                    restore(name, child["values"])
                if entry.get("image_before") is not None:
                    restore("anpr_images", entry["image_before"])
            after = self.row(conn, relation, oldkey) if before is not None else None
            inverse = {
                "old_locator": entry["new_locator"],
                "new_locator": entry["old_locator"],
                "before": entry["after"],
                "after": entry["before"],
                "children_before": entry["children_after"],
                "children_after": entry["children_before"],
                "image_before": entry.get("image_after"),
                "image_after": entry.get("image_before"),
                "action": "undo",
                "inverse_of": ref,
                "at": datetime.now(UTC).isoformat(),
                "actor": body.actor,
                "reason": body.reason,
                "evidence": entry["evidence"],
                "config_version": entry["config_version"],
                "rule_version": entry.get("rule_version"),
                "dictionary_version": entry.get("dictionary_version"),
            }
            sql = f"INSERT INTO source_edit_audit(entry_json) VALUES ({self.ph})"
            if self.dialect == "pg":
                sql += " RETURNING audit_ref"
            try:
                cur = self.execute(conn, sql, (json.dumps(inverse, sort_keys=True),))
            except Exception as exc:
                raise AuditFailure("Source audit failed; data rolled back") from exc
            inverse_ref = cur.fetchone()["audit_ref"] if self.dialect == "pg" else cur.lastrowid
            cur.close()
            return {
                "record": after.model_dump(mode="json") if after else None,
                "audit_ref": inverse_ref,
                "inverse_of": ref,
            }
