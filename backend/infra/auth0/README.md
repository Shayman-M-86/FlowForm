# Auth0 provisioning deployment package

`manifest.json` describes the configuration accompanying the Action source; it
is an inventory, not a payload to send directly to Auth0. No credentials are
stored here. No script automatically modifies a tenant.

1. Define the `users:provision` permission on the FlowForm Auth0 API. Authorize
   a dedicated machine-to-machine client for that audience and only that scope.
2. Set `FLOWFORM_AUTH0_PROVISIONING_CLIENT_ID` on the backend to that client ID.
   Bring up the backend before activating the Action: first sign-ins depend on
   its `/users/provision` endpoint being reachable from Auth0.
3. Create a Post-Login Action with `actions/provision-user.js`, using a supported
   tenant runtime that provides `fetch` and `AbortSignal.timeout`. Set the five
   required Action secrets listed in the manifest. `AUTH0_DOMAIN` is the tenant
   hostname; `FLOWFORM_API_URL` is the HTTPS API origin without a trailing slash.
   The provisioner client is separate from the application's Management client.
4. Optionally set `FLOWFORM_USER_ID_CLAIM` to match the backend's claim setting.
   Optionally set `FLOWFORM_USER_ID_METADATA_KEY` to a database/environment-specific
   metadata key; the default is `user_id`. Deploy the Action and attach it to
   the Login flow before issuing new user tokens.
5. Verify a new account gets one UUID from the backend and a token with the
   configured claim. A repeat login and refresh exchange should reuse it.
   Failure to provision must deny sign-in. Machine tokens must remain refused
   on normal user endpoints. Invalid supplied user tokens must remain 401 even
   on optional-auth respondent routes.

For migration, provision only after importing existing users by Auth0 subject
and establishing their UUID mapping. Numeric metadata is re-provisioned. A
syntactically valid UUID from another database cannot be detected locally:
reset/backfill the chosen metadata key or choose a new environment-specific
key before cutover. Existing access tokens need renewal to acquire the claim.
Record the previous Action version/binding for rollback. This package does not
perform account data conversion, authorize the machine client, or bind the
Action to the tenant on your behalf.
