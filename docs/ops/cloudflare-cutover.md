# Cloudflare cutover runbook: sitesofgrace.com behind our own Cloudflare zone

Goal: put a proxied Cloudflare zone (our account) in front of the App Platform app, so Cloudflare's bot rules
and a Managed Challenge on parameterized `/plan/` URLs stop scrapers before they reach the app. Background:
the December 2026 `/plan/` incident, where a residential-proxy scraper got around per-IP limits.

**How DigitalOcean expects this to work** ([Use an External CDN in Front of an App Platform App](https://docs.digitalocean.com/products/app-platform/how-to/configure-external-cdn/)):
- Cloudflare's origin is the app's default ingress, `sitesofgrace-vs8f9.ondigitalocean.app`, over HTTPS on port 443.
- The DNS records are proxied (orange cloud), and SSL/TLS mode is **Full** or **Full (strict)**.
- Cloudflare issues the certificate for `sitesofgrace.com`.
- The custom domains are **removed from App Platform**. If they stay, App Platform keeps trying to renew their
  certificates, the renewals fail, and the certificates can expire.

Because requests then reach the app as `sitesofgrace-vs8f9.ondigitalocean.app`, the app replaces that Host with
`sitesofgrace.com` before anything reads it (`core/origin.py`). The origin lock stops anyone from going around
Cloudflare to the ondigitalocean.app address.

Every stage below ends in a verified, working state, and each has its own rollback. Don't start a stage until
the previous one has been verified.

---

## Stage 0: prerequisites (no traffic change)

1. **Deploy the app PR.** All of its switches are off by default, so this changes nothing in production.
2. **Check the Wagtail Site record.** In Wagtail admin, go to Settings → Sites. The site must be
   hostname `sitesofgrace.com`, port **443**, and "Is default site" ticked. Stripe success and cancel URLs,
   canonical and `og:url` tags, the sitemap and RSS are all built from this record.
3. **Check the Django Sites record.** Go to `/django-admin/sites/site/1/`. The domain must be `sitesofgrace.com`
   and the name `Sites of Grace`. allauth uses it in emails, including any sent without a request.
4. **Update the privacy policy.** Add Cloudflare as a service provider first (`settings/base.py` already
   notes this for Turnstile).
5. **Generate the origin-lock secret.** Run `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
   Store it in your password manager and nowhere else. It goes in two places only: the web component's
   encrypted env var and the Cloudflare Transform Rule.
6. **Lower the TTLs.** At least 24 hours before Stage 2, set the current DNS records' TTLs to 300 seconds
   at the current DNS host, so a rollback propagates quickly.
7. **Record the current DNS.** Export the zone, or screenshot every record (apex, `www`, MX, all TXT, CNAMEs,
   CAA). Rollbacks depend on this record.
8. **Open a change record.** This is a SOC 2 change-management item: link the PR, this runbook, and who
   approves each stage.

**Rollback:** revert the PR's merge. Nothing else has changed.

## Stage 1: add the zone with every record DNS-only (no traffic change)

1. In Cloudflare, Add a site → `sitesofgrace.com` → choose a plan. Let it import the existing records.
2. **Set every record to DNS only (grey cloud)**, including the apex and `www`, which Cloudflare may proxy by
   default.
3. Compare the imported records with the Stage 0 export, one by one. Pay particular attention to:
   - **MX**, plus Resend's bounce/return-path MX and TXT on its sending subdomain, if any.
   - **SPF**: the TXT record on the apex that starts `v=spf1`.
   - **DKIM**: Resend's `resend._domainkey` record, and any other `*._domainkey` records.
   - **DMARC**: the TXT record on `_dmarc`.
   - **Verification TXT records**: Google Search Console, DigitalOcean, Stripe, and any others.
   - **CAA records**: if any exist, add Cloudflare's CAs (`letsencrypt.org`, `pki.goog`, `ssl.com`,
     `digicert.com`) or Cloudflare can't issue the certificate.
   - The **apex and `www`** must point exactly where they do today.
4. Before switching nameservers, query Cloudflare's assigned nameservers directly and compare with today's
   answers:
   ```bash
   NS=<one of the two assigned names>.ns.cloudflare.com
   for q in "sitesofgrace.com A" "sitesofgrace.com MX" "sitesofgrace.com TXT" "_dmarc.sitesofgrace.com TXT" \
            "resend._domainkey.sitesofgrace.com TXT" "www.sitesofgrace.com CNAME"; do
     set -- $q; echo "== $q"; dig +short @"$NS" "$1" "$2"; dig +short "$1" "$2"; done
   ```
   Each pair must match.

**Rollback:** delete the zone in Cloudflare. Nothing points at it yet.

## Stage 2: switch nameservers (DNS moves to Cloudflare; traffic still goes straight to App Platform)

1. **DNSSEC.** If DNSSEC is on at the registrar, turn it off first and wait for the DS record's TTL.
   Re-enable it with Cloudflare's DS record after Stage 2 has settled.
2. **Switch nameservers.** At the registrar, replace the nameservers with the two Cloudflare assigned.
   Wait until Cloudflare shows the zone **Active**.
3. **Verify:**
   - `dig +short NS sitesofgrace.com` returns the Cloudflare nameservers.
   - The site loads, and `curl -sI https://sitesofgrace.com` shows **no** `server: cloudflare`. It's grey
     cloud, so App Platform still serves the certificate.
   - **Email:** send a test to and from the domain. In the received message's headers, check
     `dkim=pass`, `spf=pass`, `dmarc=pass`. Run a test of an app email too, such as a password reset to a
     test account.
   - App Platform's Settings → Domains still shows both domains Active.

**Rollback:** set the registrar's nameservers back to the previous provider, whose zone is still intact.
Propagation follows the NS TTL, often several hours. That's why the TTLs were lowered in Stage 0.

## Stage 3: test a proxied staging subdomain (production traffic unchanged)

1. **Web component env vars** (App Platform → web component → Settings → Environment Variables, **web
   component only, not app-level**). The `migrate` and `fetch-news` jobs load production settings too.
   Set:
   - `CANONICAL_HOST=sitesofgrace.com`
   - `ORIGIN_HOSTS=sitesofgrace-vs8f9.ondigitalocean.app`
   - `ORIGIN_LOCK_SECRET=<secret>`, encrypted (type SECRET). Leave `ORIGIN_LOCK` unset (off).
   - Add `https://cf-test.sitesofgrace.com` to `CSRF_TRUSTED_ORIGINS` for the test, so forms posted from the
     test hostname pass CSRF.

   This is safe now: the rewrite only affects requests that arrive with the ondigitalocean.app Host.
2. **SSL/TLS mode.** In Cloudflare, set SSL/TLS → Overview to **Full (strict)**.
3. **Transform Rule.** Rules → Transform Rules → Modify Request Header. Add the header
   `X-Sog-Origin-Auth` with the secret, for **all incoming requests**. It's harmless before the lock is on.
4. **Staging record.** Add a DNS record `cf-test` as a CNAME to `sitesofgrace-vs8f9.ondigitalocean.app`,
   **Proxied**.
5. **Test.** Note your public IP first (`curl -s https://ifconfig.me`).
   ```bash
   curl -sI https://cf-test.sitesofgrace.com/               # expect 200 and server: cloudflare
   curl -s  https://cf-test.sitesofgrace.com/robots.txt     # Sitemap line says https://sitesofgrace.com
   ```
   Then find these requests in App Platform's runtime logs (Runtime Logs → web) and write down:
   - `host=`: the ondigitalocean.app name, or `cf-test.sitesofgrace.com`?
     - If it's `cf-test.sitesofgrace.com` and the request **failed** (404, or TLS error 525/526), App Platform
       doesn't accept that Host. Add an **Origin Rule** that sets the Host header to
       `sitesofgrace-vs8f9.ondigitalocean.app` for the zone, and retest.
     - If it's the ondigitalocean.app name, the app has rewritten it. Check a page's links and canonical
       tag: they should all say `https://sitesofgrace.com`.
   - `client=`: `do-connecting-ip`. Expect a Cloudflare address now, not yours.
   - `cf=`: `CF-Connecting-IP`. It should be **your** IP.
   - `xff=`: the chain.
6. **Choose the client-IP setting** from what you saw:
   - If `cf=` is your IP: production will use `CLIENT_IP_HEADER=HTTP_CF_CONNECTING_IP` from Stage 4.
   - If not, stop and investigate before Stage 4. Per-IP limits would otherwise group visitors by Cloudflare
     edge.
7. **Spoof check**, to show why the lock matters. Run
   `curl -s -H "CF-Connecting-IP: 1.2.3.4" https://sitesofgrace-vs8f9.ondigitalocean.app/robots.txt` and
   look at its `cf=`. If it shows `1.2.3.4`, direct requests can forge the header until Stage 6.
8. **Click through on cf-test:** home, a site page, the map (pins load), plain `/plan/` (not `/plan/?…`; see
   the Plan gate note below), sign in, and the newsletter form (posts without a CSRF error). Then go to the
   Support page, continue to Stripe Checkout, and press back: it must return to `https://sitesofgrace.com/...`.
   Don't complete a payment.

**Plan gate:** on cf-test, `do-connecting-ip` is a Cloudflare edge address, not yours, and the plan gate
(`core/plan_gate.py`) binds its cookie to that address's network. So `/plan/?…` can loop on the "One moment…"
page. That's expected in this test. Check `/plan/?…` only after `CLIENT_IP_HEADER=HTTP_CF_CONNECTING_IP` is
set in Stage 4.

**Rollback:** delete the `cf-test` record, remove the Origin Rule if you added one, and remove
`cf-test.sitesofgrace.com` from `CSRF_TRUSTED_ORIGINS`. The env vars and Transform Rule can stay; they're
harmless.

## Stage 4: proxy the apex and www (production goes through Cloudflare)

1. **Edge certificate.** Cloudflare → SSL/TLS → Edge Certificates must show an **Active** certificate covering
   `sitesofgrace.com` and `*.sitesofgrace.com`. Turn on "Always Use HTTPS".
2. **www redirect.** Rules → Redirect Rules: `www.sitesofgrace.com/*` → `https://sitesofgrace.com/${1}`, 301,
   query string preserved.
3. **Client IP.** Set `CLIENT_IP_HEADER=HTTP_CF_CONNECTING_IP` on the web component, if Stage 3 step 6 said
   so. Without it, every visitor behind one Cloudflare edge would share a rate-limit bucket. Saving restarts
   the app.
4. **Change the records:**
   - The apex becomes a **CNAME** to `sitesofgrace-vs8f9.ondigitalocean.app` (Cloudflare flattens a CNAME at
     the apex), **Proxied**.
   - `www` becomes a CNAME to the same name, **Proxied**.
   - If Stage 3 needed a Host Origin Rule, make sure it covers these hostnames too.
5. **Verify:**
   - `curl -sI https://sitesofgrace.com` shows `server: cloudflare` and a `cf-ray` header.
   - `curl -sI https://www.sitesofgrace.com/x` gives a 301 to `https://sitesofgrace.com/x`.
   - Runtime logs show `cf=` with varying real visitor IPs, and 200s for normal pages.
   - Repeat Stage 3 step 8's click-through on the real domain, this time including `/plan/?t=…`: one
     instant "One moment…" reload, then the planner. Also check a password-reset email's link host.
   - App Platform Insights shows CPU at or below the current level.

**Plan gate:** from this stage until Stage 6's origin lock, a request sent straight to the ondigitalocean.app
origin can forge `CF-Connecting-IP`, and the plan gate and per-IP limits trust it. A bot could then reuse one
cookie across its whole proxy pool again. Do Stages 4, 5 and 6 in one sitting.

**Rollback:**
1. Set the apex and `www` back to **DNS only**, with their original Stage 0 targets.
2. Remove `CLIENT_IP_HEADER`, so it falls back to `do-connecting-ip`.

The domains are still in App Platform at this point, so its certificate keeps serving.

## Stage 5: remove the domains from App Platform

Do this soon after Stage 4 is verified, so App Platform doesn't start failing certificate renewals.

1. App Platform → Settings → Domains: remove `www.sitesofgrace.com`, then `sitesofgrace.com`.
2. Leave `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` as they are: explicit values, not `${APP_DOMAIN}`.
   Remove `cf-test.sitesofgrace.com` from `CSRF_TRUSTED_ORIGINS` now.
3. **Verify** the site still loads through Cloudflare, and nothing in App Platform shows a domain error.

**Rollback:**
1. Set the apex and `www` back to DNS only with their original targets.
2. Re-add both domains in App Platform, and wait for them to show Active. Certificate issuance can take from
   minutes to an hour.

Until then, visitors may see certificate errors, so only roll back here for a real problem.

## Stage 6: turn on the origin lock

1. **Check the Transform Rule** from Stage 3 is enabled, and applies to all hostnames in the zone.
2. Set `ORIGIN_LOCK=on` on the **web component**. `ORIGIN_LOCK_SECRET` must already be set there. The app
   refuses to start with the lock on and no secret of at least 32 characters. That fails the deploy and keeps
   the previous one serving.
3. **Verify:**
   - `https://sitesofgrace.com` works normally.
   - `curl -sI https://sitesofgrace-vs8f9.ondigitalocean.app/` gives **403**.
   - `curl -sI https://sitesofgrace-vs8f9.ondigitalocean.app/health/` gives **200**: the platform's health
     check is exempt.
   - App Platform shows the deployment healthy.
4. **Rotating the secret later:**
   1. Set `ORIGIN_LOCK_SECRET=<old>,<new>`.
   2. Change the Transform Rule to `<new>`.
   3. Set `ORIGIN_LOCK_SECRET=<new>`.

   There's no 403 window at any point.

**Rollback:** set `ORIGIN_LOCK=off`, or remove it. This takes one restart.

## Stage 7: bot rules, then cleanup

1. **Security → WAF → Custom rules:** when the URI path equals `/plan/` and the URI query string isn't empty,
   take the action **Managed Challenge**. Optionally do the same for `/plan/build/` and `/plan/search/` when
   the request has no `sog_pg` or session cookie. Watch Security → Events for a day.
2. **Bot Fight Mode**, or Super Bot Fight Mode on a paid plan: turn it on.
   - **Verify** that `/health/` isn't challenged. It's reached through ondigitalocean.app, not the zone.
   - **Verify** that legitimate search engines can still fetch content pages: Search Console → URL Inspection.
3. **Retire the JS gate** (`PLANNER_JS_GATE`) if it was turned on. The Managed Challenge replaces it.
4. **Follow-up PR:**
   - Drop `xff=` from the access log format.
   - Keep `cf=`, or replace `client=` with it once `CLIENT_IP_HEADER` is the Cloudflare header.
5. **Re-enable DNSSEC** at the registrar with Cloudflare's DS record, if it was on before Stage 2.
6. **Close the change record**, with the verification evidence from each stage.

**Rollback:** turn off the WAF rule or Bot Fight Mode in Cloudflare. It takes effect at once.
