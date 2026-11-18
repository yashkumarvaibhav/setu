# `morth` — filesystem_json

Shared key: **`morth.vehicle_id`**, stored compact (`§4.6`).

This is one of **five separate diagrams**. There is deliberately no combined
one: referential integrity holds inside a source and is violated across them
(`§6.3`), so a cross-source edge would draw a constraint that does not exist.

> A document store enforces no foreign keys. The three relationship lines are key REFERENCES between documents (`case_action.case_ref`, `case_action.officer_id`, `challan_payment.challan_no`): the wrapper declares them so context discovery can walk them, and nothing in the store checks them. `reported_by` is an EMBEDDED object inside each enforcement_case document, not a reference -- it is shown separately only so its two name fields are visible (H4, H8). `challan` and `enforcement_case` remain independent documents that happen to share a vehicle_id value.

```mermaid
erDiagram
    enforcement_case ||--o{ case_action : "case_ref"
    officer ||--o{ case_action : "officer_id"
    challan ||--o{ challan_payment : "challan_no"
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
    officer {
        string officer_id PK
        string officer_name
        string rank
        string zone
        string posted_on
    }
    case_action {
        string action_id PK
        string case_ref FK
        string officer_id FK
        string action
        string taken_on
        string remarks
    }
    challan_payment {
        string receipt_no PK
        string challan_no FK
        string attempted_on
        string payment_mode
        number amount_inr
        string status
    }
    reported_by_embedded {
        string first_name
        string last_name
    }
```
