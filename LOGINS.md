# Demo logins

Demo environment only. All data is fictional.

**Password for every user:** `Demo!2026pass`

**One-time code:** open <http://localhost:5173/dev/tokens> in a second tab. It shows the current 6-digit code for each user (codes change every 30 seconds). Pick the row that matches the company and user ID you are signing in with. A code works only once, so wait for the next one if you sign in twice in a row.

| Page | URL |
|---|---|
| Web app | <http://localhost:5173> |
| Client sign-in | <http://localhost:5173/login> |
| Bank staff sign-in | <http://localhost:5173/backoffice/login> |
| One-time codes | <http://localhost:5173/dev/tokens> |
| Demo mailbox / SMS | <http://localhost:5173/dev/mailbox>, <http://localhost:5173/dev/sms> |
| API reference | <http://localhost:8000/docs> |

## Client users

Enter a **Company ID**, **User ID** and the password.

| Company ID | User ID | Role |
|---|---|---|
| `northwind` | `treasurer1` | Treasury manager: the best all-round demo user |
| `northwind` | `admin1`, `admin2` | Company administrators (a second administrator approves changes) |
| `northwind` | `init1`, `init2` | Payment initiators |
| `northwind` | `appr1`, `appr2` | Payment approvers |
| `northwind` | `rel1` | Payment releaser |
| `northwind` | `pospay1` | Positive pay decisions |
| `northwind` | `rec1` | Receivables clerk |
| `northwind` | `card1` | Card administrator |
| `northwind` | `audit1` | Auditor |
| `northwind` | `viewer1` | Read-only |
| `riverton`, `greenfield`, `harbor` | same user IDs as above | Other client companies |
| `maple` | (2 users) | Small client |
| `northwind-log`, `northwind-mfg`, `northwind-retail` | (a few users each) | Northwind subsidiaries |

## Bank staff (Back Office)

Sign in at `/backoffice/login`. There is no company ID.

| User ID | Role |
|---|---|
| `platform1` | Platform administrator: everything, including the simulator control panel at `/backoffice/dev` |
| `ops1` | Payment operations |
| `fraud1` | Fraud analyst |
| `comp1` | Compliance (sanctions) |
| `spec1` | Client specialist (messages, onboarding) |
| `content1` | Help and Academy content |

## Quick start

1. Open <http://localhost:5173/dev/tokens> in one tab.
2. Open <http://localhost:5173/login> in another. Enter `northwind`, `treasurer1`, `Demo!2026pass`.
3. Copy the code from the `northwind` / `treasurer1` row of the tokens page into the verification step.

See `README.md` and `docs/DEMO_SCRIPT.md` for what to try.
