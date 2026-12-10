/**
 * Auth0 Post-Login Action: zero-bootstrap authentication.
 * See docs/architecture/authentication.md.
 *
 * Puts the FlowForm user UUID into every access token, so the API never
 * translates an Auth0 identity into a user while handling a request.
 *
 * - On the first sign-in, calls FlowForm's POST /users/provision with a
 *   client-credentials token, then saves the returned UUID in app_metadata.
 * - Later sign-ins and refresh-token exchanges read the UUID from app_metadata
 *   and never call FlowForm.
 * - If provisioning fails, the sign-in is denied. A token without the claim
 *   would only be refused by the API.
 *
 * Secrets (Action settings):
 *   AUTH0_DOMAIN          tenant domain, e.g. flowform.au.auth0.com
 *   FLOWFORM_API_URL      e.g. https://api.flow-form.com.au (no trailing slash)
 *   FLOWFORM_AUDIENCE     the FlowForm API identifier (FLOWFORM_AUTH0_AUDIENCE)
 *   PROVISIONER_CLIENT_ID      machine-to-machine application with the
 *   PROVISIONER_CLIENT_SECRET  users:provision permission on the FlowForm API
 *
 * The claim name must match the API's FLOWFORM_AUTH0_USER_ID_CLAIM setting.
 */

const USER_ID_CLAIM = "https://flow-form.com.au/user_id";
const TOKEN_CACHE_KEY = "flowform-provisioner-token";
const DISPLAY_NAME_MAX = 100; // SHORT_TEXT in app/models/schema/limits.py
const REQUEST_TIMEOUT_MS = 5000;

exports.onExecutePostLogin = async (event, api) => {
  const metadataKey = event.secrets.FLOWFORM_USER_ID_METADATA_KEY || "user_id";
  const claim = event.secrets.FLOWFORM_USER_ID_CLAIM || USER_ID_CLAIM;
  let userId = event.user.app_metadata?.[metadataKey];

  if (!validUserId(userId)) {
    try {
      userId = await provision(event, api);
    } catch (error) {
      console.log(`FlowForm provisioning failed: ${error.message}`);
      api.access.deny("We couldn't finish signing you in. Please try again.");
      return;
    }
    api.user.setAppMetadata(metadataKey, userId);
  }

  api.accessToken.setCustomClaim(claim, userId);
};

async function provision(event, api) {
  const response = await fetch(`${event.secrets.FLOWFORM_API_URL}/users/provision`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${await provisionerToken(event, api)}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      auth0_user_id: event.user.user_id,
      email: event.user.email,
      email_verified: event.user.email_verified === true,
      display_name: displayName(event.user),
    }),
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  });
  if (!response.ok) {
    throw new Error(`provision returned ${response.status}`);
  }
  const { user_id: userId } = await response.json();
  if (!validUserId(userId)) {
    throw new Error("provision returned no user_id");
  }
  return userId;
}

// A client-credentials token for the FlowForm API, cached across executions.
async function provisionerToken(event, api) {
  const cached = api.cache.get(TOKEN_CACHE_KEY);
  if (cached?.value) {
    return cached.value;
  }
  const response = await fetch(`https://${event.secrets.AUTH0_DOMAIN}/oauth/token`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      grant_type: "client_credentials",
      client_id: event.secrets.PROVISIONER_CLIENT_ID,
      client_secret: event.secrets.PROVISIONER_CLIENT_SECRET,
      audience: event.secrets.FLOWFORM_AUDIENCE,
    }),
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  });
  if (!response.ok) {
    throw new Error(`client credentials returned ${response.status}`);
  }
  const { access_token: token, expires_in: expiresIn } = await response.json();
  // Expire a minute early so a cached token is never sent stale.
  api.cache.set(TOKEN_CACHE_KEY, token, {
    expires_at: Date.now() + Math.max(expiresIn - 60, 0) * 1000,
  });
  return token;
}

// Auth0 fills "name" with the email for database sign-ups; send only a real name.
function displayName(user) {
  const name = (user.name ?? "").trim();
  if (!name || name === user.email) {
    return null;
  }
  return name.slice(0, DISPLAY_NAME_MAX);
}

function validUserId(value) {
  return typeof value === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
}
