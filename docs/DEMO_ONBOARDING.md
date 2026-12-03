# Demo guide: onboarding, KYB, health and hierarchy (phase 27)

Everything outside the app is simulated. These magic values make each outcome repeatable.

## Apply as a prospect
Open `/onboard` (no sign-in). Fill the form and start. The page shows your **reference** (for example `ONB-1A2B3C`) and an **access code**. Keep both: they are the only way back in.
Email and phone codes are in the dev mailbox (`/dev/mailbox`) and SMS outbox (`/dev/sms`).

## Business name triggers (registry, FI-146)
| Put this in the legal name | Result |
|---|---|
| `dissolved` or `suspended` | Registry status is not active. Blocks the KYB stage. |
| `mismatch` | Registered name differs, so the case goes to review. |
| `newco` | Formed under a year ago, adds risk points. |
| fewer than 3 letters | Not found. |

## Sanctions (FI-148)
The demo list holds invented names: Volkov Maritime Holdings, Hassan Al Rahmani, Silvercrest Trading FZE, Dmitri Kozlenko, Orion Petrochemicals Ltd. Matching ignores word order, punctuation and suffixes like LLC. A hit blocks the stage until compliance clears it (with a reason) or confirms it (which declines the case).

## EIN (FI-149)
`98xxxxxxx` no match, `99xxxxxxx` not issued, anything that is not nine digits or is all zeros is invalid. Any other number matches. A bad EIN blocks activation.

## Owners (FI-147)
Add every owner of 25% or more and one control person. The ownership provider returns one 100% owner named "Owner of <business>"; use that name for a clean pass. A name with `splitowners` returns two 50% owners.

## Documents
The checklist follows entity type, products and risk. Uploads are simulated: the file name is read, and a file called like `w9_Acme_123456789.pdf` is checked against the application (name and EIN). Staff accept or reject each item; a rejection needs a reason, which the applicant sees.

## Agreements
Staff send agreements from the case. In dev, the case page can act as the provider for a signer. A real provider calls `POST /auth/onboard/webhook/esign` with an `X-Signature` header (HMAC-SHA256 of the body with the app secret). Repeats change nothing.

## Activation
A second person activates. The person who owns the case cannot. Every stage before activation must be completed or waived (waiving needs `bo.onboarding.waive` and a reason).

## Client health
`/backoffice/sam/client-health` shows each company's score from adoption, product use, fraud risk and attrition risk, each with reasons. Weights are in `backend/app/health/weights.yaml`; attrition comes from `backend/app/risk/scorers/client_health.yaml`; product rules from `backend/app/health/nbp_rules.yaml`.

## Hierarchy
`/backoffice/sam/hierarchy`. Choose **Build from companies** once. Set a value at a parent and choose how lower nodes may change it (not at all, tighten only, loosen up to a bound, freely). A rule set at the top binds every node below. Closing a node shows a preview of what it will do, needs a second person, runs once, and ends with a certificate. A node with no sign-in and no payment for 180 days becomes dormant and cannot start new payments until a checker reactivates it.
