# Identity-provider drill

The unit tests stub the IdP. This drill runs the real thing: Keycloak with the `av` realm from
`deploy/keycloak/realm.json`, an OIDC client with PKCE enforced, and two users (`alice`, verified email; `mallory`,
unverified).

```bash
docker compose -f docker-compose.keycloak.yml up -d --wait
AV_LIVE_IDP_URL=http://localhost:8080/realms/av pytest tests/live_idp -m live_idp
docker compose -f docker-compose.keycloak.yml down
```

CI runs it on every push as the `live-idp` job (OIDC, SAML against a Keycloak SAML client, and SCIM 2.0 over a real server process). The tests prove these things against Keycloak itself:

| Check | What it shows |
|---|---|
| Login | The browser flow ends in a redirect to the web UI carrying a one-time `#handoff=` code. Redeeming it once yields a session that `/api/auth/whoami` accepts; a second redemption is refused. |
| Wrong password | Keycloak issues no code, so no session can be minted. |
| Replayed state | A callback with a valid `code` and `state` but without the binding cookie is refused (400). |
| Device flow | `av login`'s device code is approved through the real IdP login and exchanged for a bearer token. |
| SAML | A signed assertion from a Keycloak SAML client logs the user in once; a replayed or tampered assertion is refused; an off-site RelayState is never followed; single logout, by an administrator or signed by Keycloak itself, ends the session. |
| SCIM | Okta's create/replace/deactivate sequence and Entra's group sync run over a real TCP connection; paging, filters, `204` bodies and bad tokens behave. |

## Quarterly drill against your own IdP

Once per quarter, with a non-production client on your real IdP (Okta, Entra ID, Google Workspace):

1. Create an OIDC provider: `av idp add --kind oidc --name drill --issuer <issuer> --client-id <id> --client-secret <secret>`.
2. `av idp test drill` — discovery document and JWKS reachable, clock skew within tolerance.
3. Log in as a normal user in a browser, then `av login --provider drill` for the device flow; `av whoami` shows the mapped roles.
4. Disable the user at the IdP and confirm the next login is refused; with SCIM configured, confirm the account is suspended within one sync interval.
5. Record the date and result in your change log. Rotate the client secret and repeat step 3.

SAML and SCIM are covered by unit tests with a stubbed signature check; run steps 1-4 with `--kind saml` against a test
application to cover them live, because they need the `xmlsec1` binary this repository's CI does not install.

More checks in the same job: logging in twice gives one user, an issuer that does not match is refused, a client secret the IdP rejects
never yields a session, and an unreachable IdP answers with a gateway error instead of crashing.

## Okta and Microsoft Entra ID

`tests/live_idp/test_hosted_oidc.py` runs against your own tenant. The job `live-idp-hosted` skips with a warning until its secrets
exist, so a fresh clone stays green. Create one OIDC web application per provider, then store its values as repository secrets.

| Provider | Create | Redirect URI | Secrets |
|---|---|---|---|
| Okta | An "OIDC - Web Application" with the authorization-code grant; assign it to a test user | `https://<your registry>/api/auth/oidc/<provider id>/callback` | `AV_OKTA_ISSUER` (`https://<org>.okta.com` or `.../oauth2/default`), `AV_OKTA_CLIENT_ID`, `AV_OKTA_CLIENT_SECRET` |
| Entra ID | An app registration, platform "Web", a client secret; supported account type "this directory only" | the same | `AV_ENTRA_ISSUER` (`https://login.microsoftonline.com/<tenant id>/v2.0`), `AV_ENTRA_CLIENT_ID`, `AV_ENTRA_CLIENT_SECRET` |

The provider id appears when the test registers the provider; for a real registry, create the provider first with `av idp add`. The
automated checks cover discovery, the authorization redirect (PKCE, state, nonce), and refusal of a callback the registry did not start.
The interactive login on the hosted page is a manual step.
