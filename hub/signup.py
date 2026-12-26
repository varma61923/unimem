from __future__ import annotations

import logging

from starlette.requests import Request
from starlette.responses import HTMLResponse, Response

from hub import audit
from hub.abuse import make_named_limiter, rate_limit_key, reject_unstorable_text
from hub.admin import _CSS, _FORM_GUARD_SCRIPT, h, html_headers, refuse_cross_origin, secret_field
from hub.auth import issue_api_key
from hub.db import session_scope
from hub.models import Organization
from hub.ui_kit import THEME_SCRIPT

logger = logging.getLogger("unimem.hub.signup")

SIGNUP_PATH = "/signup"
ACTOR_SELF_SERVE_SIGNUP = "self-serve-signup"

MIN_NAME_CHARS = 2
MAX_NAME_CHARS = 200

_EXTRA_CSS = """
body{
  background:radial-gradient(900px 460px at 14% -8%,
    color-mix(in srgb,var(--accent-soft) 90%,transparent),transparent 62%),
  radial-gradient(740px 420px at 90% 105%,
    color-mix(in srgb,var(--info-soft) 72%,transparent),transparent 60%),var(--bg);
  min-height:100vh}
.brand-row{display:inline-flex;align-items:center;gap:.55rem;font-weight:720;letter-spacing:-.02em;font-size:1rem}
.brand-mark{width:28px;height:28px;border-radius:8px;display:grid;place-items:center;background:var(--accent-grad);
  color:#fff;box-shadow:0 2px 8px color-mix(in srgb,var(--accent) 32%,transparent),inset 0 1px 0 rgba(255,255,255,.22)}
.signin{width:100%;max-width:30.5rem;margin:3.25rem auto;padding:2.2rem 2.25rem 1.9rem;background:var(--surface);
  border:1px solid var(--rule);border-radius:var(--radius-lg);box-shadow:var(--shadow-lg)}
.signin h1{margin-bottom:.45rem}
.signin form{margin-top:1.25rem}
.signin label{display:block;font-size:.81rem;font-weight:620;color:var(--ink-2)}
.signin input{width:100%;padding:.65rem .78rem;font:inherit;border:1px solid var(--rule);
  border-radius:var(--radius-sm);min-height:44px;background:var(--surface);color:var(--ink);margin:.4rem 0 1rem;
  box-shadow:var(--shadow-xs);transition:border-color .14s var(--ease),box-shadow .14s var(--ease)}
.signin input:focus{outline:none;border-color:var(--accent);
  box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 18%,transparent)}
.signin button{width:100%;padding:.68rem 1.1rem;font:inherit;font-weight:620;border-radius:var(--radius-sm);
  border:1px solid color-mix(in srgb,var(--accent) 85%,#000);min-height:44px;background:var(--accent-grad);
  color:#fff;cursor:pointer;box-shadow:var(--shadow-xs),inset 0 1px 0 rgba(255,255,255,.18);
  transition:filter .14s var(--ease)}
.signin button:hover{filter:brightness(1.06)}
.err{color:var(--bad);background:var(--bad-soft);border:1px solid color-mix(in srgb,var(--bad) 25%,transparent);
  border-radius:var(--radius-sm);padding:.6rem .8rem;font-size:.87rem;margin:.65rem 0 0}
.share-box{background:var(--surface-2);border:1px solid var(--rule);border-radius:var(--radius);
  padding:.95rem 1.1rem;margin:1rem 0 1.25rem}
.share-box input{width:100%;padding:.52rem .65rem;font:inherit;font-size:.84rem;
  font-family:var(--mono);border:1px solid var(--rule);
  border-radius:var(--radius-sm);margin:.4rem 0;background:var(--surface);color:var(--ink)}
.rev{font-family:var(--mono);font-size:.82rem;color:var(--muted)}
.hp{position:absolute;left:-9999px;top:-9999px}
"""

_BRAND_MARK = (
    '<span class="brand-mark" aria-hidden="true">'
    '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" '
    'stroke-width="2.2" stroke-linecap="round">'
    '<path d="M3.6 14.2c2.8-6.2 5.2-6.2 8 0s5.2 6.2 8 0"/>'
    '<circle cx="20.4" cy="8.2" r="1.7" fill="currentColor" stroke="none"/></svg></span>'
)

_FORM = """
<div class="signin">
<h1>Create your UniMem account</h1>
<p class="sub">Free plan: 50,000 monthly API recalls, 1,000 traces, 5 agents, and 20 Knowledge Base queries/month.
No credit card. Your API key is shown once on the next page, so keep this tab open until you copy it.</p>
{error}
<form method="post" action="{path}">
<label>Organization or team name<input name="org_name" maxlength="200" required autofocus></label>
<div class="hp" aria-hidden="true">
<label>Leave this field blank<input name="website" tabindex="-1" autocomplete="off"></label>
</div>
<button type="submit">Create account</button>
</form>
</div>
"""

_ISSUED = """
<div class="signin">
<h1>Account created</h1>
<p class="sub">Store this key now — it is never shown again, and anyone holding it has full
access to this organization's memory.</p>
<div class="share-box"><b id="api-key-label">Your API key</b>
{key_field}</div>
<p class="sub">Organization id: <span class="rev">{org_id}</span></p>
<p><a href="{console_path}/signin">Sign in to the console →</a>, or use this key directly with
the <code>unimem</code> CLI or an MCP client.</p>
</div>
"""


def _page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{h(title)} · UniMem</title>{THEME_SCRIPT}<style>{_CSS}{_EXTRA_CSS}</style></head><body>"
        f'<header class="bar"><div class="in"><span class="brand-row">{_BRAND_MARK}<b>UniMem</b></span></div></header>'
        f"<main>{body}</main>{_FORM_GUARD_SCRIPT}</body></html>",
        headers=html_headers(THEME_SCRIPT, _FORM_GUARD_SCRIPT),
    )


def add_signup_routes(
    app, session_factory, *, trusted_proxy_hops: int = 0, console_path: str = "/app", config=None
) -> None:
    signup_limiter = make_named_limiter(config, 1, 2, "signup")

    async def signup_page(request: Request) -> Response:
        return _page("Create account", _FORM.format(path=SIGNUP_PATH, error=""))

    async def signup(request: Request) -> Response:
        allowed, _retry_after = await signup_limiter.check(rate_limit_key(request, trusted_proxy_hops))
        if not allowed:
            return _page(
                "Create account",
                _FORM.format(
                    path=SIGNUP_PATH,
                    error='<p class="err" role="alert">Too many signups from this address. Try again shortly.</p>',
                ),
            )
        form = await request.form()
        if str(form.get("website") or "").strip():
            logger.info("signup rejected: honeypot field filled")
            return _page(
                "Create account",
                _FORM.format(
                    path=SIGNUP_PATH,
                    error='<p class="err" role="alert">Something went wrong. Please try again.</p>',
                ),
            )
        org_name = str(form.get("org_name") or "").strip()
        try:
            reject_unstorable_text(org_name, "org_name")
        except ValueError:
            org_name = ""  # an embedded NUL or lone surrogate: refuse like any invalid name
        if not (MIN_NAME_CHARS <= len(org_name) <= MAX_NAME_CHARS):
            return _page(
                "Create account",
                _FORM.format(
                    path=SIGNUP_PATH,
                    error=f'<p class="err" role="alert">Organization name must be {MIN_NAME_CHARS}-'
                    f"{MAX_NAME_CHARS} characters.</p>",
                ),
            )
        async with session_scope(session_factory, operator=True) as session:
            org = Organization(name=org_name)
            session.add(org)
            await session.flush()
            issued = await issue_api_key(session, org.id)
            await audit.record(
                session,
                actor=ACTOR_SELF_SERVE_SIGNUP,
                action="create_org",
                org_id=org.id,
                target_type="org",
                target_id=org.id,
                summary=f"name={org_name!r} via self-serve signup",
            )
            org_id = org.id
        return _page(
            "Account created",
            _ISSUED.format(
                key_field=secret_field(issued.raw_key, "api-key-label"),
                org_id=h(org_id),
                console_path=console_path,
            ),
        )

    app.add_route(SIGNUP_PATH, signup_page, methods=["GET"])
    app.add_route(SIGNUP_PATH, refuse_cross_origin(signup), methods=["POST"])
