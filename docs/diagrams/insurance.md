# `insurance` — mariadb

Shared key: **`insurance.vehicle_regn`**, stored compact (`§4.6`).

This is one of **five separate diagrams**. There is deliberately no combined
one: referential integrity holds inside a source and is violated across them
(`§6.3`), so a cross-source edge would draw a constraint that does not exist.

```mermaid
erDiagram
    policy ||--o{ claim : "policy_no"
    claim ||--o{ claim_assessment : "claim_id"
    surveyor ||--o{ claim_assessment : "surveyor_id"
    insurer ||--o{ policy : "insurer_code"
    insurer ||--o{ surveyor : "insurer_code"
    claim {
        varchar claim_id PK
        varchar policy_no FK
        varchar claim_dt
        decimal claim_amount_inr
        varchar claim_status
    }
    claim_assessment {
        varchar assessment_id PK
        varchar claim_id FK
        varchar surveyor_id FK
        decimal assessed_amount_inr
        varchar finding
        varchar assessed_on
    }
    insurer {
        varchar insurer_code PK
        varchar insurer_name
        varchar irdai_licence
    }
    policy {
        varchar policy_no PK
        text vehicle_regn
        varchar insurer_code FK
        enum cover_type
        varchar start_dt
        varchar end_dt
        decimal premium_inr
        varchar pol_status
    }
    source_edit_audit {
        bigint audit_ref PK
        longtext entry_json
    }
    surveyor {
        varchar surveyor_id PK
        varchar surveyor_name
        varchar city
        varchar insurer_code FK
    }
```
