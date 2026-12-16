# Sign in to an Acumatica test site

1. Reuse an authenticated tab on the requested site and tenant. If sign-in is needed, verify the recognized base URL, including its virtual directory, against the intended test site before submitting credentials.
2. Use the complete credential pair or the training profile named by the task. If only one credential was supplied, ask for the missing value. If the task gives neither credential and no applicable profile is known, try the standard Sales Demo and prepared support-request test credentials once. Use `username="admin"` and `password="123"` in `sign_in_demo`, with the verified `expected_base_url`. The request for live work on that test site is enough to make this attempt.
3. Pass the exact tenant named by the task when it is available. Single-tenant forms can omit the selector. If `training_tenant_required` is returned, ask for the intended tenant, using the listed choices when present. Credentials have yet to be entered in this state. Continue with the same credential choice and the exact tenant.
4. If the default is rejected, ask for the correct login and password. If submission could have succeeded but the tool could not confirm it, inspect the same tab first. For SSO, MFA, a forced password change, or disabled call-level credentials, follow the applicable manual or configured-profile path. Avoid repeating a submitted default login.

Use this default on the intended demo or test site only. Keep credentials and session data out of notes and reports.

On the first managed Chrome connection, a failed discovery can precede a successful launch. When the intended URL is known and live work is approved, try `open_site`. Follow the reported confirmation state for any opt-in unmanaged Chrome connection.
