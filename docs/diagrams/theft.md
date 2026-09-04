# `theft` — sqlite

Shared key: **`theft.veh_reg_num`**, stored lowercase (`§4.6`).

This is one of **five separate diagrams**. There is deliberately no combined
one: referential integrity holds inside a source and is violated across them
(`§6.3`), so a cross-source edge would draw a constraint that does not exist.

```mermaid
erDiagram
    scrappage {
        text cert_no PK
        text veh_reg_num
        text scrapped_on
        text facility_code
        text facility_name
        real hulk_weight_kg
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
