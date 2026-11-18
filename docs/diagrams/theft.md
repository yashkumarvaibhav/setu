# `theft` — sqlite

Shared key: **`theft.veh_reg_num`**, stored lowercase (`§4.6`).

This is one of **five separate diagrams**. There is deliberately no combined
one: referential integrity holds inside a source and is violated across them
(`§6.3`), so a cross-source edge would draw a constraint that does not exist.

```mermaid
erDiagram
    theft_report ||--o{ recovery_event : "fir_no"
    scrappage ||--o{ scrap_inspection : "cert_no"
    theft_report ||--o{ theft_investigation : "fir_no"
    recovery_event {
        text recovery_id PK
        text fir_no FK
        text recovered_on
        text recovery_location
        text vehicle_condition
    }
    scrap_inspection {
        text inspection_id PK
        text cert_no FK
        text inspector_name
        text inspected_on
        text outcome
        text notes
    }
    scrappage {
        text cert_no PK
        text veh_reg_num
        text scrapped_on
        text facility_code
        text facility_name
        real hulk_weight_kg
    }
    theft_investigation {
        text investigation_id PK
        text fir_no FK
        text investigating_officer
        text stage
        text last_update_on
        text summary
    }
    theft_report {
        text fir_no PK
        text veh_reg_num
        text reported_on
        text police_station
        text district
        text recovery_status
    }
```
