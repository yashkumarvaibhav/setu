# `rto` — postgresql

Shared key: **`rto.registration_mark`**, stored hyphenated (`§4.6`).

This is one of **five separate diagrams**. There is deliberately no combined
one: referential integrity holds inside a source and is violated across them
(`§6.3`), so a cross-source edge would draw a constraint that does not exist.

```mermaid
erDiagram
    registration ||--o{ fitness : "registration_mark"
    registration ||--o{ hypothecation : "registration_mark"
    owner ||--o{ ownership_transfer : "from_owner_id"
    registration ||--o{ ownership_transfer : "registration_mark"
    owner ||--o{ ownership_transfer : "to_owner_id"
    owner ||--o{ registration : "owner_id"
    fitness {
        text registration_mark PK, FK
        date fitness_valid_upto
        date puc_valid_upto
    }
    hypothecation {
        text registration_mark PK, FK
        text financier_name
        boolean hp_active
    }
    owner {
        integer owner_id PK
        text owner_full_name
        text father_name
        text address_line
        text city
        text state
        text pincode
        text mobile
    }
    ownership_transfer {
        text transfer_id PK
        text registration_mark FK
        integer from_owner_id FK
        integer to_owner_id FK
        date transferred_on
        text reason
    }
    registration {
        text registration_mark PK
        text chassis_no UK
        text engine_no
        integer owner_id FK
        text make
        text model
        text variant
        text fuel
        text vehicle_class
        date registered_on
        text rto_code
        text colour
    }
    source_edit_audit {
        bigint audit_ref PK
        text entry_json
    }
```
