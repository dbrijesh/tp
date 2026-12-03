# Error codes

Every error response has the shape `{"error": {"code", "message", "details", "trace_id"}}`. Messages are written for end users; `details` carries field errors and hints.

| Code | HTTP | Default message |
|---|---|---|
| `ACCOUNT_LOCKED` | 423 | This user is locked after too many failed attempts. Try again later or contact your administrator. |
| `ALREADY_ACTIONED` | 409 | You have already acted on this item. |
| `BANK_BLOCKED` | 422 | This bank cannot be used for payments. |
| `BANK_NOT_APPROVED` | 422 | This beneficiary bank has not been approved for your company yet. |
| `CONFLICT` | 409 | Someone else changed this item. Reload and try again. |
| `CREDIT_APPROVAL_REQUIRED` | 422 | This needs credit approval. |
| `CUTOFF_PASSED` | 422 | The cut-off time for this payment type has passed. Choose the next business day. |
| `DUPLICATE_PAYMENT` | 409 | A similar payment already exists. Give a reason to continue. |
| `FILE_INVALID` | 422 | The file could not be read. See the row errors. |
| `FORBIDDEN` | 403 | You do not have permission to do this. Ask your company administrator for access. |
| `FORMAT_REJECTED` | 422 | The payment message failed format checks. See the field hint and repair it. |
| `FRAUD_HOLD` | 422 | This item is on hold for a security review. |
| `IDEMPOTENCY_CONFLICT` | 409 | This request key was already used with different content. |
| `INSUFFICIENT_FUNDS` | 422 | The debit account does not have enough available balance. |
| `INTERNAL` | 500 | Something went wrong on our side. Quote the trace ID if you contact support. |
| `INVALID_CREDENTIALS` | 401 | The company ID, user ID or password is not correct. |
| `INVALID_TRANSITION` | 409 | This item cannot move to that status from where it is now. |
| `LIMIT_EXCEEDED` | 422 | This amount is over your limit. |
| `MFA_INVALID` | 401 | That verification code is not correct or has expired. |
| `MFA_REQUIRED` | 401 | Enter your verification code to finish signing in. |
| `NOT_FOUND` | 404 | We could not find what you asked for. |
| `PAYEE_COOL_OFF` | 422 | Bank details for this payee changed recently. Payments are held until the cool-off ends. |
| `PAYEE_NOT_APPROVED` | 422 | This payee is not active yet. It needs approval first. |
| `RATE_LIMITED` | 429 | Too many requests. Wait a moment and try again. |
| `SANCTIONS_HIT` | 422 | This payment needs a compliance review before it can proceed. |
| `SELF_APPROVAL` | 403 | You cannot approve an item you created. |
| `SERVICE_NOT_ENABLED` | 403 | This service is not enabled for your company. |
| `SESSION_EXPIRED` | 401 | Your session timed out. Sign in again. |
| `STEP_UP_REQUIRED` | 401 | Confirm it is you with a verification code to continue. |
| `UNAUTHENTICATED` | 401 | Please sign in to continue. |
| `UNSUPPORTED` | 400 | That option is not supported. |
| `VALIDATION_ERROR` | 422 | Some fields need attention. Check the highlighted fields and try again. |
