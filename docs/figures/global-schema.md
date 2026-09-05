# Global (mediated) schema — seven GAV views (`§7`)

This is **not** a combined ER of the five sources. Those five diagrams live
in `docs/diagrams/` and deliberately share no edges (`§6.3`). What follows is
the *target* the matcher scores against and the GAV compiler emits: seven
views, none materialized except as `§18` allows, and **no verdict column** —
a verdict is a computation over these views (`§14`), never a stored field.

`vrn` is the canonical registration number. It exists in no source in that
exact role; `§11` produces it. `InsuranceCover` is one row per policy, not
per vehicle, so overlapping cover stays visible (`§13`).

```mermaid
erDiagram
    Vehicle {
        string vrn PK
        string make
        string model
        string variant
        string fuel
        string vehicle_class
        string chassis_no
        string engine_no
        date registered_on
        string rto_code
    }
    Owner {
        string vrn PK
        string owner_name
        string father_name
        string address
        string city
        string state
        string pincode
        string mobile
    }
    InsuranceCover {
        string vrn
        string policy_no PK
        string insurer_name
        string cover_type
        date valid_from
        date valid_to
        string cover_status
    }
    Sighting {
        string vrn
        int read_id PK
        timestamp seen_at
        string location
        string camera_id
        float confidence
        float speed_kmph
        string body_type_seen
    }
    Legal {
        string vrn PK
        date fitness_valid_upto
        date puc_valid_upto
        bool hp_active
        string financier
    }
    Adverse {
        string vrn
        string reference PK
        string kind
        date occurred_on
        string detail
        string resolution
    }
    Enforcement {
        string vrn
        string case_ref PK
        date opened_on
        string category
        string severity
        string case_status
    }
```
