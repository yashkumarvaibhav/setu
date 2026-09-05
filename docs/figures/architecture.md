# Process topology

Seven long-running processes. The load-bearing line is the one that is **not**
drawn: there is no arrow from the mediator to any database. The mediator holds
**NO DB CREDENTIALS** and reaches every source only through that source's
wrapper API.

Four storage technologies across five isolated stores — SQLite appears twice,
in two files that never open each other.

```mermaid
flowchart TB
  GUI["GUI :7200<br/>Jinja2 + vanilla JS"] -->|HTTP| MED["Mediator :7100<br/>NO DB CREDENTIALS"]
  MED --> ANPR["anpr :7101<br/>JSON"]
  MED --> INS["insurance :7102<br/>XML"]
  MED --> RTO["rto :7103<br/>JSON"]
  MED --> THF["theft :7104<br/>CSV"]
  MED --> MOR["morth :7105<br/>JSON"]
  ANPR --> S1["SQLite"]
  INS --> S2["MariaDB :7107"]
  RTO --> S3["PostgreSQL :7106"]
  THF --> S4["SQLite"]
  MOR --> S5["filesystem JSON"]
  GUI -.->|never imports| MED
```

The GUI calls the mediator over HTTP. It does not import mediator code, so it
cannot bypass federation and read a source directly.

Ports bind to `127.0.0.1` only: wrappers 7101–7105, mediator 7100, GUI 7200,
engine containers 7106–7107.
