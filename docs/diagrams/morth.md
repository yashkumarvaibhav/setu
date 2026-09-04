# `morth` — filesystem_json

Shared key: **`morth.vehicle_id`**, stored compact (`§4.6`).

This is one of **five separate diagrams**. There is deliberately no combined
one: referential integrity holds inside a source and is violated across them
(`§6.3`), so a cross-source edge would draw a constraint that does not exist.

> No relationship lines: this store has none. `reported_by` is an EMBEDDED object inside each enforcement_case document, not a foreign key to a table -- it is shown separately only so its two name fields are visible (H4, H8). `challan` and `enforcement_case` are independent documents that happen to share a vehicle_id value.

```mermaid
erDiagram
    enforcement_case {
        string case_ref PK
        string vehicle_id
        string opened_on
        string category
        string severity
        string status
        object reported_by
        object evidence_bundle
    }
    challan {
        string challan_no PK
        string vehicle_id
        string issued_on
        string section
        number amount_inr
        boolean paid
    }
    reported_by_embedded {
        string first_name
        string last_name
    }
```
