# TaskFlow – Intelligent Priority Scheduler (DSA Case Study #55)

A multi-user priority task scheduling SaaS application powered by Python's `heapq` binary min-heap (`HeapScheduler`) and benchmarked against an unsorted list implementation (`ListScheduler`). Lower priority number = higher priority (`1` Critical to `5` Very Low); ties are broken strictly by system-assigned arrival order `(priority, arrival_order)` to preserve FIFO ordering.

## Key Features
- **Modular DSA Engine**: Separate `heap_scheduler.py` (`HeapScheduler`, `InstrumentedHeap`, `ascii_tree`) and `list_scheduler.py` (`ListScheduler`) modules shared by both the terminal CLI and Flask web application.
- **Authentication & RBAC**: Flask-Login session management, Werkzeug password hashing, CSRF protection (`Flask-WTF`), and strict `user` / `admin` role separation.
- **Isolated User Queues**: SQLite persistence (`Flask-SQLAlchemy`) where each user's `HeapScheduler` is reconstructed from their own pending tasks.
- **User Panel**: Personal dashboard, task management (search, filter, extract, clear), completed history, live SVG binary min-heap visualizer, algorithm comparison, benchmarks, and profile management.
- **Admin Panel**: System overview with real database telemetry, user management (activate/deactivate with self-lockout and last-admin guards), global task inspector with logged actions, system analytics, and benchmarking.
- **Password Recovery & SMTP/OTP**: Single-use expiring reset tokens and 6-digit OTPs, with Gmail SMTP configuration in `.env` and transparent development fallback when SMTP credentials are not configured.
- **Terminal Mode Preserved**: Interactive 9-option console menu (`python main.py`).

## Setup (Windows PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Copy `.env.example` to `.env` and configure:
- `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE` (or set `DB_TYPE=sqlite` for local SQLite).
- `SECRET_KEY` and optional Gmail SMTP App Password (`ankushay1234@gmail.com`) for live OTP/reset email delivery.

## Database & Admin Provisioning (MySQL Workbench / SQLite)
```powershell
# Verify MySQL (or SQLite) connection
flask --app app test-db

# Auto-create `taskflow_db` schema & tables (or run schema_mysql.sql in MySQL Workbench)
flask --app app init-db

# Securely create an Administrator account (never hardcoded)
flask --app app create-admin
```

## Execution
```powershell
# Web application (http://127.0.0.1:5000)
python app.py

# Terminal execution mode
python main.py

# Automated test suite
pytest -v

# Standalone full benchmark (sizes 100-10000, 5 reps -> results/)
python benchmark.py
```

## Routes Overview
- **Public**: `/`, `/login`, `/signup`, `/forgot-password`, `/reset-password/<token>`, `/reset-password-otp`
- **User Panel**: `/user/dashboard`, `/user/tasks`, `/user/completed`, `/user/heap`, `/user/compare`, `/user/benchmarks`, `/user/profile`
- **Admin Panel**: `/admin/dashboard`, `/admin/users`, `/admin/tasks`, `/admin/analytics`, `/admin/benchmarks`, `/admin/profile`

## Complexity Summary
| Operation | HeapScheduler (`heapq`) | ListScheduler (unsorted) |
|---|---|---|
| Insert | `O(log n)` | `O(1)` amortized |
| Extract Min | `O(log n)` | `O(n)` scan |
| Peek Next | `O(1)` | `O(n)` scan |
| Space | `O(n)` | `O(n)` |

## User Dashboard
<img width="1912" height="1087" alt="image" src="https://github.com/user-attachments/assets/a17e7135-ae60-423a-96b9-db40aa7a7e41" />
## Admin Dashboard
<img width="1917" height="1092" alt="image" src="https://github.com/user-attachments/assets/a375a59c-d7f1-4b46-b96a-3e8338c60c7b" />
## Benchmark User side
<img width="1917" height="1086" alt="image" src="https://github.com/user-attachments/assets/11891a7c-0ffb-4bc1-abc5-4b1f20717ceb" />
## Task Added via terminal
<img width="1416" height="742" alt="image" src="https://github.com/user-attachments/assets/5cca555e-8599-40a3-92d0-d87bbecbc20a" />

