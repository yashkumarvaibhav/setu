# `anpr` — sqlite

Shared key: **`anpr.plate_text`**, stored spaced (`§4.6`).

This is one of **five separate diagrams**. There is deliberately no combined
one: referential integrity holds inside a source and is violated across them
(`§6.3`), so a cross-source edge would draw a constraint that does not exist.

```mermaid
erDiagram
    plate_reads ||--o{ anpr_images : "read_id"
    plate_reads ||--o{ observed_vehicle : "read_id"
    cameras ||--o{ plate_reads : "camera_id"
    anpr_image_versions {
        text version PK
    }
    anpr_images {
        integer read_id PK
        text image_ref
        text binding
        text sha256
        integer byte_size
        integer width
        integer height
        text generator_version
        text degradation
    }
    cameras {
        text camera_id PK
        text location_name
        real latitude
        real longitude
        text highway_code
        text jurisdiction
    }
    observed_vehicle {
        integer read_id PK
        text body_type
        text colour_seen
        integer axle_count
        text make_seen
        text model_seen
    }
    plate_edit_audit {
        integer audit_ref PK
        integer read_id
        text entry_json
    }
    plate_reads {
        integer read_id PK
        text plate_text
        real ocr_confidence
        text camera_id FK
        text captured_at
        integer lane_no
        real speed_kmph
        text image_ref
    }
    source_edit_audit {
        integer audit_ref PK
        text entry_json
    }
```
