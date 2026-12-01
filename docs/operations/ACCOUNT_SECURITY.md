# Account security

The **Account Security** page lists active sign-ins and shows when each was created and expires. Revoking one sign-in leaves other sign-ins for the account active. A password change, password recovery, account status change, or an account-wide revocation invalidates all prior sign-ins.

Account holders can change their password from this page. New passwords require at least 15 characters. The account activity records a password change without retaining the password.

## Invitations and recovery

1. Sign in as a department administrator or super administrator and open **Account Security**.
2. To invite someone, enter their institutional details and confirm with your current password. A faculty invitation requires an employee ID. A student invitation requires an existing roster record with the matching email and department.
3. To recover an account, find it by institutional email, verify the requester through the institution's recovery process, and issue a recovery code. An inactive invitation can receive a replacement setup code. A suspended account requires a separate status review.
4. Deliver the code privately to the verified recipient. The recipient enters it under **Use an invitation or recovery code** on the sign-in page and chooses a password. Codes expire after 24 hours for setup or 30 minutes for recovery.
5. Use the managed account's session list to revoke an individual sign-in and record the reason.

The API returns a code once and stores its digest. A successful redemption consumes the code and invalidates other outstanding codes and existing sessions for that account. Issuance and redemption are audited without storing the plaintext code. Department administrators can manage recovery within their department for faculty and students. Super administrator and developer recovery remains an institutional operation.

## Privileged authenticators

1. Store a dedicated Fernet key in the institution's secret store and set `AUTH_MFA_ENCRYPTION_KEY` on the API service. Generate the key once per environment with `python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'`. Keep a protected recovery copy of the key separate from database backups.
2. Apply the database migrations and leave `AUTH_REQUIRE_PRIVILEGED_MFA=false` during enrollment. Each principal, department administrator, and developer signs in, opens **Account Security**, and enters their current password under **Authenticator**.
3. Add a time-based entry with the setup key in an authenticator app and enter a six-digit code before setup expires. Store the eight recovery codes in a private password manager or institutional recovery store. Enrollment ends prior sessions.
4. Test a new sign-in for each privileged account. A sign-in needs a fresh authenticator code or one unused recovery code. Using a recovery code consumes it. Generating replacement recovery codes requires the current password and a fresh authenticator code. It invalidates all previous recovery codes.
5. Set `AUTH_REQUIRE_PRIVILEGED_MFA=true` on all API instances after verifying every privileged account. Enforcement rejects privileged sessions issued without an authenticator or recovery code.

If an authenticator is lost, an unused recovery code permits sign-in. Escalate device replacement or loss of every factor to the institutional account custodian. Handle the authenticator encryption key as a recovery dependency when restoring a database.

## Session migration and lifetime

Sign-ins issued after the schema upgrade have separate session records. Legacy access tokens can run until their existing expiry or be exchanged for a tracked session through refresh. Tracked refresh rotates the current session generation. The previous token can no longer access the API or refresh again. The session has an absolute lifetime configured by `AUTH_SESSION_MAX_HOURS`, which defaults to 168 hours. Apply Alembic migrations before starting the upgraded API.

After restoration of a backup, treat restored sessions and account codes as historical. Revoke them before restoring access if the snapshot predates a revocation or password change. Keep production issuance limited to routinely verified institutional operators.

## Technical operator accounts

The `DEVELOPER` role can manage its own sign-ins and authenticator and view system readiness. Principals and authorized institutional staff own student records, enrollment, attendance, and audit data. Use a separate named institutional account for an approved administrative assignment.
