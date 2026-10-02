# ARARBOT Security / Frontend Review Handoff

Date: 2026-05-21
Workspace: `/home/nghia/ararbot-inspect`
Preview: `http://103.172.79.210:8002/login/`

## Summary

Reviewed and patched the Django/Docker preview for clear security issues, dashboard/chat UI stability, dead-code candidates, and smoke-tested login/page access.

The preview is intentionally still in development mode (`DEBUG=True`, HTTP, temporary secret key). Do not treat the current `.env` as production-ready.

## Security Fixes Applied

- Removed hardcoded Flowise fallback credentials from `core/facebook_views.py`.
- Facebook OAuth app-list endpoint now requires login and no longer returns `app_secret`.
- Facebook OAuth start/connect/callback now require an authenticated session and scope page lookup to the logged-in user/company.
- Facebook sync endpoints now require login and CSRF; the Facebook Pages UI now sends the CSRF token.
- Facebook webhook verification token no longer has a default fallback.
- Facebook webhook POST can require `X-Hub-Signature-256` in production through `FACEBOOK_REQUIRE_SIGNATURE=True`.
- Flowise webhooks can require `X-Flowise-Webhook-Secret`, `X-Webhook-Secret`, or Bearer auth through `FLOWISE_WEBHOOK_REQUIRE_SECRET=True`.
- Flowise webhook logging no longer prints full incoming payloads by default.
- Bearer token cache keys now use SHA-256 digests instead of raw tokens.
- `X-Request-ID` is sanitized before propagating to logs/response headers.
- Logout now requires POST + CSRF instead of GET.
- Login has a fixed-window rate limit.
- Customer views now use `@login_required`, avoid traceback disclosure, and validate fuzzy-match threshold input.
- `.dockerignore` and `.gitignore` now exclude local backups/dumps/archives from image context and accidental git staging.

## Frontend / Dashboard Fixes Applied

- Added stability overrides for dashboard and conversation detail panes:
  - fixed panel/item radius to 8px;
  - reduced hover layout movement;
  - constrained grid columns and message bubble width;
  - protected long words/URLs from overflowing chat bubbles;
  - stabilized composer input/button sizes;
  - added reduced-motion handling.
- Facebook Pages toast rendering no longer injects message text through `innerHTML`.
- Logout UI changed from a link to a POST form.

## Frontend Production Pass Applied

- Added `core/static/css/platform.css` as a shared production UI layer loaded after page CSS:
  - consistent neutral dashboard palette with channel-specific accents;
  - 8px card/button/input radius;
  - stable dashboard/chat panel dimensions;
  - responsive mobile behavior for dashboard, chat, customer, sales, and Facebook pages;
  - reduced-motion support.
- Added `core/static/js/app-ui.js` for shared safe DOM helpers and production console noise reduction.
- Refined dashboard, conversation detail, and Facebook Pages templates to reduce emoji-heavy operational UI and inline styling.
- Hardened label dropdown rendering in dashboard/chat templates so label names/descriptions are inserted with DOM APIs instead of raw HTML.
- Hardened toast rendering in `core/static/js/toast.js`; toast messages now use `textContent`.
- Rebuilt the embeddable chat widget:
  - `core/static/js/chat-widget.js` now builds widget DOM through element APIs;
  - bot messages preserve line breaks without injecting raw HTML;
  - widget CSS was normalized for production;
  - legacy minified/embed/obfuscated widget files now delegate to the audited widget implementation instead of carrying duplicate hidden code.
- Demo/test routes in `core/urls.py` are now registered only when `DEBUG=True`.
- Static collection was normalized:
  - `chatdash/staticfiles.py` ignores `*.bak.*`, dumps, SQL, sqlite, and logs;
  - `STATICFILES_DIRS` no longer duplicates `core/static`;
  - DEBUG static serving now uses `staticfiles_urlpatterns()`.

## Files Changed

- `.dockerignore`
- `.gitignore`
- `chatdash/settings.py`
- `chatdash/urls.py`
- `chatdash/staticfiles.py`
- `core/customer_views.py`
- `core/decorators.py`
- `core/facebook_views.py`
- `core/middleware.py`
- `core/sales_api_views.py`
- `core/sales_views.py`
- `core/static/css/base.css`
- `core/static/css/chat-widget.css`
- `core/static/css/chat.css`
- `core/static/css/dashboard.css`
- `core/static/css/platform.css`
- `core/static/js/app-ui.js`
- `core/static/js/chat-widget.js`
- `core/static/js/mobilecity-widget-embed.js`
- `core/static/js/mobilecity-widget-embed_1.js`
- `core/static/js/mobilecity-widget-embed_2.js`
- `core/static/js/mobilecity-widget.min.js`
- `core/static/js/mobilecity-widget.obf.js`
- `core/static/js/toast.js`
- `core/templates/core/base.html`
- `core/templates/core/conversation_detail.html`
- `core/templates/core/dashboard.html`
- `core/templates/core/facebook_pages_manage.html`
- `core/tests.py`
- `core/views.py`

## Verification

- `docker compose ... build`: passed.
- `python manage.py check`: passed, no issues.
- `python manage.py test -v 1`: 90 tests passed.
- Static JS syntax check with `node --check`: passed for all files in `core/static/js`.
- Static JS unsafe-pattern scan: no `innerHTML`, `insertAdjacentHTML`, `outerHTML`, `document.write`, `eval`, or `new Function` remains in `core/static/js`.
- CSS brace check: passed for the primary CSS files.
- `git diff --check`: passed.
- `collectstatic --clear --noinput`: passed; backup/dump/log files are ignored.
- `pip-audit -r requirements.txt`: no known vulnerabilities found at scan time.
- Targeted Bandit scan on changed Django files: 0 high, 0 medium, 11 low findings remaining.
- `curl http://127.0.0.1:8002/healthz/`: HTTP 200.
- `curl` asset smoke:
  - `/static/css/platform.css`: 200
  - `/static/js/app-ui.js`: 200
  - `/static/js/chat-widget.js`: 200
  - `/static/js/mobilecity-widget.min.js`: 200
- Docker services: `postgres`/`redis` healthy, `web` healthy, `celery` and `celery-gsheet` running.

## Login Smoke Tests

Admin account:

- `/admin-console/`: 200
- `/admin-console/companies/`: 200
- `/statistics/`: 200
- `/kpi-dashboard/`: 200
- `/settings/`: 200
- `/facebook/pages/`: 200
- `/customers/`: 200
- `/sales/`: 200

Company test account:

- user: `review_agent`
- company slug: `review-company`
- password was delivered in chat only, not written to this file.
- `/review-company/`: 200
- `/review-company/conversations/`: 200
- `/statistics/`: 200
- `/kpi-dashboard/`: 200
- `/settings/`: 200
- `/customers/`: 200
- `/sales/`: 200

## Dead-Code Candidates

Do not delete these without owner confirmation. They appear unreferenced or legacy/demo, but may still be used manually:

- Top-level duplicate modules: `facebook_views.py`, `facebook_oauth.py`, `facebook_urls.py`, `facebook_models.py`, `facebook_api.py`, `integrations.py`.
- Legacy copies: `core/views_1.py`, `core/facebook_views_1.py`, `core/facebook_views_2_3.py`, `chatdash/settings_1.py`.
- Demo/test HTML: `test-*.html`, `widget-*.html`, `core/templates/core/chat-test-demo*.html`, `core/templates/core/test-dashboard-simple.html`, `core/templates/core/widget-simple-demo.html`.
- Static widget duplicates/minified/obfuscated files should be regenerated from one source before cleanup.
- Current pass converted the legacy widget bundle entrypoints into compatibility loaders; keep them for existing embed URLs until external users are migrated to the canonical loader.

Vulture high-confidence results after excluding migrations were small: unused import candidates in `admin.py`/`models.py` are mostly side-effect imports and should not be removed casually.

## Remaining Production Tasks

- Replace preview `.env` values:
  - `ENVIRONMENT=production`
  - `DEBUG=False`
  - real `DJANGO_SECRET_KEY`
  - `ALLOWED_HOSTS=arar.vn,...`
  - HTTPS `CSRF_TRUSTED_ORIGINS`
  - `SESSION_COOKIE_SECURE=True`
  - `CSRF_COOKIE_SECURE=True`
  - `SECURE_SSL_REDIRECT=True`
  - HSTS settings after HTTPS is confirmed.
- Set and rotate:
  - `FACEBOOK_APP_SECRET`
  - `FACEBOOK_WEBHOOK_VERIFY_TOKEN`
  - `FACEBOOK_REQUIRE_SIGNATURE=True`
  - `FLOWISE_WEBHOOK_SECRET`
  - `FLOWISE_WEBHOOK_REQUIRE_SECRET=True`
  - `FLOWISE_API_TOKEN`
- Rotate any old Flowise token that was ever committed or exposed.
- Finish Nginx/Certbot host setup for `arar.vn` when sudo access is available.
- Review and either remove or archive legacy/demo files in a separate cleanup PR.
- Regenerate minified widget assets from source if the widget is still used.

## References

- Django deployment checklist: https://docs.djangoproject.com/en/4.2/howto/deployment/checklist/
- pip-audit: https://github.com/pypa/pip-audit
- Bandit: https://bandit.readthedocs.io/
