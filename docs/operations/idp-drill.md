# Identity-provider drill

The unit tests stub the IdP. This drill runs the real thing: Keycloak with the `av` realm from
`deploy/keycloak/realm.json`, an OIDC client with PKCE enforced, and two users (`alice`, verified email; `mallory`,
unverified).

```bash
docker compose -f docker-compose.keycloak.yml up -d --wait
AV_LIVE_IDP_URL=http://localhost:8080/realms/av pytest tests/live_idp -m live_idp
docker compose -f docker-compose.keycloak.yml down
```

CI runs it on every push as the `live-idp` job. The tests prove four things against Keycloak itself:

| Check | What it shows |
|---|---|
| Login | The browser flow ends in a redirect to the web UI carrying a session token that `/api/auth/whoami` accepts. |
| Wrong password | Keycloak issues no code, so no session can be minted. |
| Replayed state | A callback with a valid `code` and `state` but without the binding cookie is refused (400). |
| Device flow | `av login`'s device code is approved through the real IdP login and exchanged for a bearer token. |

## Quarterly drill against your own IdP

Once per quarter, with a non-production client on your real IdP (Okta, Entra ID, Google Workspace):

1. Create an OIDC provider: `av idp add --kind oidc --name drill --issuer <issuer> --client-id <id> --client-secret <secret>`.
2. `av idp test drill` — discovery document and JWKS reachable, clock skew within tolerance.
3. Log in as a normal user in a browser, then `av login --provider drill` for the device flow; `av whoami` shows the mapped roles.
4. Disable the user at the IdP and confirm the next login is refused; with SCIM configured, confirm the account is suspended within one sync interval.
5. Record the date and result in your change log. Rotate the client secret and repeat step 3.

SAML and SCIM are covered by unit tests with a stubbed signature check; run steps 1-4 with `--kind saml` against a test
application to cover them live, because they need the `xmlsec1` binary this repository's CI does not install.
