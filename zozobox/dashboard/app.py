"""Parent dashboard web app (SPEC 8), FastAPI + Jinja2, server-rendered.

    app = create_app(store, printer)          # tests: fastapi.testclient.TestClient(app)
    python -m zozobox.dashboard --data-dir ~/.local/share/zozobox --host 127.0.0.1 --port 8791

It runs as its own process with its own Store connection. Its only call to an
outside service is Suggest places, which asks Claude. It never talks to the
box's cloud: changes that the cloud must know about (withholding the child's
message) go into the store outbox as control records (docs/SYNC.md), and the
sync client delivers them.
"""


import contextlib
import hashlib
import hmac
import io
import json
import logging
import math
import re
import secrets
import threading
import time
import zoneinfo
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import quote, urlencode, urlsplit

from ..phone_line import (
    MAX_CALLERS, MAX_PER_DAY, Caller, PhoneLine, dump_phone_line, effective, new_caller_id,
    new_link, parse_phone_line,
)
from ..store import RECORD_MESSAGE, Kind, RecStatus, Slot, Store, StoreError
from ..store.settings import DEFAULT_CHILD_NAME, HOLD_KINDS, SPECS, SettingsError, child_names
from ..sync.client import enqueue_withhold
from ..today import card_image
from . import queries as Q
from .auth import (
    AUTH_FILE_NAME,
    SCRYPT_N,
    LoginLimiter,
    PasswordFile,
    Session,
    SessionCodec,
    check_new_password,
    new_session,
)
from .templates import CSS, JS, TEMPLATES

if TYPE_CHECKING:
    from ..boxconfig import AppSettings
    from ..content import ClaudeAPI

log = logging.getLogger(__name__)

COOKIE_NAME = "zozobox_session"
CONFIRM_WORD = "PURGE"
WITHHOLD_EVENT = Q.WITHHOLD_EVENT
REPRINT_FAILED_EVENT = "error"

NAV = [
    ("/", "Home"),
    ("/approvals", "Approvals"),
    ("/recordings", "Recordings"),
    ("/archive", "Archive"),
    ("/mood", "Mood"),
    ("/stats", "Stats"),
    ("/reprint", "Reprint"),
    ("/settings", "Settings"),
]

HOLD_LABELS = dict(zip(HOLD_KINDS, (
    "{Child}'s outgoing messages", "Stories", "Letter cards",
    "Coloring pages", "Weather cards", "Spoken phrases and names",
    "Soundboard clips made by the computer voice",
), strict=True))

# Flash messages are chosen by code so nothing user-supplied is reflected.
FLASH: dict[str, tuple[str, bool]] = {
    "approved": ("Approved. It can be served now.", False),
    "replaced": ("Approved, but a newer one has already replaced it.", False),
    "rejected": ("Rejected. It won't be served.", False),
    "approved_message": ("Approved.", False),
    "rejected_message": ("Rejected. It won't be played.", False),
    "replaced_message": ("Approved, but a newer message has already replaced it.", False),
    "withheld_child": ("Withheld on the box. Check cloud confirmation below. Until confirmed, the message may still play or publish.", True),
    "withheld_caller": ("Withheld. {Child} won't hear this message.", False),
    "withheld": ("Withheld.", False),
    "purged": ("Purged permanently from the box.", False),
    "purge_confirm": (f"Not purged: type {CONFIRM_WORD} to confirm.", True),
    "reprinted": ("Sent to the printer.", False),
    "print_failed": ("The printer couldn't print that. Check that it's switched on, has paper "
                     "and the lid is closed, then try again.", True),
    "print_missing": ("That print's image file is missing from the box, so it can't be reprinted.", True),
    "print_quiet": ("It's quiet hours, so the printer is resting. Tick “print anyway” to print now.", True),
    "print_unlogged": ("Printed, but the reprint couldn't be added to the archive.", True),
    "saved": ("Settings saved.", False),
    "phone_line_saved": ("Phone line saved.", False),
    "phone_line_new_names": ("Phone line saved. New names are usually voiced within a day. If "
                             "spoken phrases wait for your OK, they then wait in Approvals.",
                             False),
    "phone_line_no_listener": ("Phone line saved, but nobody hears your child's messages now. "
                               "Choose who does, and save again.", False),
    "link_off": ("The link is off. It stops working within a minute or so while the box "
                 "is online.", False),
    "password_changed": ("Password changed. Other devices are logged out.", False),
    "not_found": ("That item no longer exists.", True),
    "error": ("Something went wrong; it has been logged.", True),
}

_REC_ID = re.compile(r"^[A-Za-z0-9_]{1,100}$")  # docs/SYNC.md rec_id rule


@dataclass
class DashboardConfig:
    auth_file: Path | None = None            # default: <data_dir>/dashboard_auth.json
    app: "AppSettings | None" = None
    cookie_secure: bool = False              # True when served over HTTPS only
    session_max_age_s: float = 30 * 86400
    login_max_failures: int = 5              # per client, per window
    login_max_global_failures: int = 20      # all clients, per window
    login_window_s: float = 300.0
    scrypt_n: int = SCRYPT_N
    archive_page_size: int = 200
    max_concurrent_kdf: int = 2              # scrypt calls at once (~16 MiB each)
    # When set, /setup (choosing the first parent password) needs this token
    # (?token=... or the form field), so nobody else on the LAN can claim the
    # dashboard before the parent does. The CLI generates one (see
    # zozobox.dashboard.__main__); None = open setup (tests, local dev).
    setup_token: str | None = None
    setup_token_file: Path | None = None     # removed once the password is set


LOOPBACK = ("127.0.0.1", "::1", "localhost")


def login_client_key(peer: str | None, headers) -> str:
    """Who a login attempt is counted against (LoginLimiter's per-client limit).

    Under pi-ops the dashboard binds 127.0.0.1 and is reached only through
    `tailscale serve`, so every request's socket peer is loopback. Keying on it
    would make the per-client limit one shared bucket: one parent's typos would
    lock every parent out. For a loopback peer, the Tailscale identity that
    serve adds is used instead: Tailscale-User-Login (a user's device; serve
    replaces any copy the client sent), else the last X-Forwarded-For entry
    (the one serve appended: the tailnet address of a tagged device). Without
    either it stays the shared loopback bucket. A non-loopback peer (a LAN
    bind, tests) is keyed on its address and the headers are ignored, since
    any client could send them. The global limit applies either way.
    """
    if not peer:
        return "unknown"
    if peer not in LOOPBACK and not peer.startswith("127."):
        return peer
    login = (headers.get("tailscale-user-login") or "").strip()
    if login and len(login) <= 256:
        return f"ts:{login.lower()}"
    xff = [p.strip() for p in (headers.get("x-forwarded-for") or "").split(",") if p.strip()]
    if xff and len(xff[-1]) <= 64:
        return f"fwd:{xff[-1]}"
    return peer


class _NeedAuth(Exception):
    def __init__(self, next_path: str = "/"):
        self.next_path = next_path


class _BadCSRF(Exception):
    pass


class _NotFound(Exception):
    pass


def safe_next(target: str | None) -> str:
    """Only same-site absolute paths are allowed as a post-login redirect."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    parts = urlsplit(target)
    if parts.scheme or parts.netloc or any(ord(ch) < 32 for ch in target):
        return "/"
    return target


def resolve_media(media_dir: Path, rel: str) -> Path:
    """Map a URL path to a file under media_dir, refusing anything that could
    escape it (.., absolute paths, backslashes, NUL, hidden/temp files,
    symlinks pointing outside) or that isn't a known media type."""
    if not rel or len(rel) > 512 or "\x00" in rel or "\\" in rel or rel.startswith("/"):
        raise _NotFound()
    parts = rel.split("/")
    if any(p in ("", ".", "..") or p.startswith(".") or p.startswith("~") for p in parts):
        raise _NotFound()
    ext = Path(parts[-1]).suffix.lower()
    if ext not in Q.MEDIA_TYPES:
        raise _NotFound()
    base = media_dir.resolve()
    try:
        path = (base / rel).resolve(strict=True)
        path.relative_to(base)
    except (OSError, ValueError, RuntimeError):
        raise _NotFound() from None
    if not path.is_file():
        raise _NotFound()
    return path


def _fmt_size(n: Any) -> str:
    try:
        f = float(n)
    except (TypeError, ValueError):
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(f) < 1024 or unit == "TB":
            return f"{f:.0f} {unit}" if unit == "B" else f"{f:.1f} {unit}"
        f /= 1024
    return f"{f:.1f} TB"


def _fmt_phone(n: str) -> str:
    """+15555550123 -> (555) 555-0123; other countries' numbers stay as they are."""
    m = re.fullmatch(r"\+1(\d{3})(\d{3})(\d{4})", n)
    return "({}) {}-{}".format(*m.groups()) if m else n


def _contact_card(number: str, name: str, last: str) -> str:
    """The number to call as a contact file (vCard 3.0) under the child's name. iPhones
    take the number's label from X-ABLabel, Android from the X- type."""
    if name == DEFAULT_CHILD_NAME:
        last = ""
    first, last = (re.sub(r"([\\,;])", r"\\\1", n) for n in (child_names(name)["Child"], last))
    return "\r\n".join(["BEGIN:VCARD", "VERSION:3.0", f"N:{last};{first};;;",
                        f"FN:{first} {last}".rstrip(), f"item1.TEL;TYPE=X-Voicemail:{number}",
                        "item1.X-ABLabel:Voicemail", "END:VCARD", ""])


def _fmt_remaining(s: Any) -> str:
    try:
        s = float(s)
    except (TypeError, ValueError):
        return ""
    if s <= 0:
        return "review window over"
    m = int(math.ceil(s / 60))
    h, m = divmod(m, 60)
    if h and not m:
        return f"{h} h left"
    return (f"{h} h " if h else "") + f"{m} min left"


def _claude_from_env() -> "ClaudeAPI":
    """The Claude client for Suggest places: a parent is waiting, so it gives up sooner
    than the nightly job. Imported here so the dashboard starts without the AI packages."""
    from ..content import Clients, ContentConfig

    return Clients.from_env(
        replace(ContentConfig.from_env(), api_timeout_s=60, api_max_retries=1)).claude


def create_app(
    store: Store,
    printer: Any,
    *,
    config: DashboardConfig | None = None,
    clock: Callable[[], float] = time.time,
    claude_factory: Callable[[], "ClaudeAPI"] | None = None,
) -> Any:
    """Build the dashboard app. `printer` implements zozobox.printer.Printer
    (print_image(img), raising PrinterError); `clock` returns Unix seconds and
    drives session expiry and login rate limiting (store times come from the
    store's own clock). `claude_factory` builds the client for Suggest places on
    first use (default: from the environment)."""
    from fastapi import Depends, FastAPI, Form, Request
    from fastapi.responses import (
        FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response,
    )
    from jinja2 import DictLoader, Environment, select_autoescape

    from ..boxconfig import AppConfig, AppSettings
    from ..engine.sources import DirPhraseBook, StorePhraseBook, StoreSoundboard

    cfg = config or DashboardConfig()
    box = AppConfig(data_dir=Path(store.data_dir), app=cfg.app or AppSettings())
    soundboard = StoreSoundboard(store, box.soundboard_dir)
    phrases = StorePhraseBook(store, fallback=DirPhraseBook(box.phrases_dir))
    pw = PasswordFile(cfg.auth_file or Path(store.data_dir) / AUTH_FILE_NAME, scrypt_n=cfg.scrypt_n)
    boot_secret = secrets.token_bytes(32)  # signs anonymous sessions before setup
    limiter = LoginLimiter(clock, cfg.login_max_failures, cfg.login_max_global_failures,
                           cfg.login_window_s)
    print_lock = threading.Lock()
    kdf_slots = threading.BoundedSemaphore(max(1, cfg.max_concurrent_kdf))
    zones_cache: list[str] = []
    claude_lock = threading.Lock()
    claude_cache: list["ClaudeAPI"] = []

    env = Environment(loader=DictLoader(TEMPLATES), autoescape=select_autoescape(default=True),
                      trim_blocks=True, lstrip_blocks=True)

    def f_local(dt: Any, fmt: str = "%a %b %d %H:%M") -> str:
        if not isinstance(dt, datetime):
            return ""
        try:
            return store.settings.local(dt).strftime(fmt)
        except Exception:
            return dt.strftime(fmt)

    env.filters.update(
        local=f_local,
        size=_fmt_size,
        remaining=_fmt_remaining,
        media_kind=Q.media_kind,
        sound_url=lambda clip: "/sound/" + Q.sound_id(clip),
        media_url=lambda rel: "/media/" + quote(str(rel), safe="/"),
        phone=_fmt_phone,
        contact_card=_contact_card,
        tojson_pretty=lambda v: json.dumps(v, indent=2, ensure_ascii=False, default=str),
    )

    app = FastAPI(title="Button box dashboard", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store
    app.state.printer = printer
    app.state.passwords = pw
    app.state.limiter = limiter

    def kdf(fn: Callable[..., Any], *args: Any) -> Any:
        """Run a scrypt-backed call with bounded concurrency (memory on a Pi 3)."""
        with kdf_slots:
            return fn(*args)

    # -- sessions -------------------------------------------------------------
    def secret() -> bytes:
        return pw.secret() or boot_secret

    def load_session(request: Request) -> Session:
        s = getattr(request.state, "session", None)
        if s is not None:
            return s
        now = clock()
        d = SessionCodec.decode(request.cookies.get(COOKIE_NAME), secret())
        s = None
        if d is not None:
            iat, csrf = d.get("iat"), d.get("csrf")
            if (isinstance(iat, (int, float)) and isinstance(csrf, str) and len(csrf) >= 16
                    and -300 <= now - iat <= cfg.session_max_age_s):
                s = Session(csrf=csrf, auth=bool(d.get("auth")), gen=str(d.get("gen") or ""),
                            iat=float(iat))
                gen = pw.generation()
                if s.auth and (gen is None or not hmac.compare_digest(s.gen, gen)):
                    s = None
        if s is None:
            s = new_session(now)
        request.state.session = s
        return s

    def start_session(request: Request, *, auth: bool) -> Session:
        s = new_session(clock(), auth=auth, gen=(pw.generation() or "") if auth else "")
        request.state.session = s
        return s

    def client_key(request: Request) -> str:
        return login_client_key(request.client.host if request.client else None,
                                request.headers)

    # -- dependencies -----------------------------------------------------------
    def authed(request: Request) -> Session:
        s = load_session(request)
        if not s.auth or not pw.exists():
            q = request.url.query
            raise _NeedAuth(request.url.path + (f"?{q}" if q else ""))
        return s

    def csrf_ok(request: Request, csrf_token: str = Form("")) -> Session:
        s = load_session(request)
        origin = request.headers.get("origin")
        if origin and origin != "null":
            host = request.headers.get("host", "")
            if urlsplit(origin).netloc.lower() != host.lower():
                raise _BadCSRF()
        if not csrf_token or not hmac.compare_digest(csrf_token.encode(), s.csrf.encode()):
            raise _BadCSRF()
        return s

    def authed_csrf(request: Request, s: Session = Depends(authed),
                    _c: Session = Depends(csrf_ok)) -> Session:
        return s

    # -- rendering --------------------------------------------------------------
    def render(request: Request, name: str, status: int = 200, **ctx: Any) -> HTMLResponse:
        s = load_session(request)
        code = request.query_params.get("msg")
        saved_name = Q.safe(lambda: store.settings.child_name, DEFAULT_CHILD_NAME, "settings")
        names = child_names(saved_name, Q.PANEL_CHILD)
        if "flash" not in ctx and code in FLASH:
            text, ctx["flash_bad"] = FLASH[code]
            ctx["flash"] = text.format(**names)
        nav_pending = 0
        if s.auth:
            nav_pending = Q.safe(lambda: Q.waiting_count(store), 0, "approvals")
        html = env.get_template(name).render(
            csrf=s.csrf, authed=s.auth, nav=NAV, active=ctx.pop("active", None),
            nav_pending=nav_pending, saved_name=saved_name,
            child_name=names["child"], Child_name=names["Child"],
            hold_labels={k: v.format(**names) for k, v in HOLD_LABELS.items()},
            hold_phrases={k: v.lower().format(**names) for k, v in HOLD_LABELS.items()}, **ctx,
        )
        return HTMLResponse(html, status_code=status)

    def redirect(path: str, msg: str | None = None, **params: Any) -> RedirectResponse:
        q = {k: v for k, v in params.items() if v not in (None, "")}
        if msg:
            q["msg"] = msg
        return RedirectResponse(path + (("?" + urlencode(q)) if q else ""), status_code=303)

    # -- middleware / errors ------------------------------------------------------
    @app.middleware("http")
    async def headers_and_cookie(request: Request, call_next):
        response = await call_next(request)
        s = getattr(request.state, "session", None)
        if s is not None and s.dirty:
            token = SessionCodec.encode(s.payload(), secret())
            response.set_cookie(COOKIE_NAME, token, max_age=int(cfg.session_max_age_s),
                                httponly=True, samesite="lax", secure=cfg.cookie_secure,
                                path="/")
        h = response.headers
        h.setdefault("Content-Security-Policy",
                     "default-src 'self'; img-src 'self' data:; media-src 'self'; "
                     "style-src 'self' 'unsafe-inline'; script-src 'self'; object-src 'none'; "
                     "frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(_NeedAuth)
    async def need_auth(request: Request, exc: _NeedAuth):
        if not pw.exists():
            return RedirectResponse("/setup", status_code=303)
        nxt = safe_next(exc.next_path)
        return RedirectResponse("/login" + (f"?{urlencode({'next': nxt})}" if nxt != "/" else ""),
                                status_code=303)

    @app.exception_handler(_BadCSRF)
    async def bad_csrf(request: Request, exc: _BadCSRF):
        return render(request, "error.html", 403, heading="Form expired",
                      message="That form was out of date or came from somewhere else. "
                              "Go back, reload the page and try again.")

    @app.exception_handler(_NotFound)
    async def not_found(request: Request, exc: _NotFound):
        return render(request, "error.html", 404, heading="Not found",
                      message="That page or file doesn't exist.")

    @app.exception_handler(404)
    async def http_404(request: Request, exc: Exception):
        return render(request, "error.html", 404, heading="Not found",
                      message="That page or file doesn't exist.")

    @app.exception_handler(Exception)
    async def crashed(request: Request, exc: Exception):
        log.exception("dashboard: error handling %s %s", request.method, request.url.path)
        return HTMLResponse("<!doctype html><title>Error</title><p>Something went wrong; it has "
                            "been logged. <a href=\"/\">Back</a></p>", status_code=500)

    # -- static -----------------------------------------------------------------
    @app.get("/static/style.css", include_in_schema=False)
    def style_css():
        return Response(CSS, media_type="text/css",
                        headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/static/app.js", include_in_schema=False)
    def app_js():
        return Response(JS, media_type="application/javascript",
                        headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"ok": True}

    # -- setup / login / logout -----------------------------------------------------
    def _setup_token_ok(token: str) -> bool:
        if not cfg.setup_token:
            return True
        return hmac.compare_digest(token.encode(), cfg.setup_token.encode())

    def _setup_locked(request: Request):
        return render(request, "setup_locked.html", 403, title="Set up")

    @app.get("/setup")
    def setup_page(request: Request, token: str = ""):
        if pw.exists():
            return redirect("/login")
        if not _setup_token_ok(token):
            return _setup_locked(request)
        return render(request, "setup.html", title="Set up", setup_token=token)

    @app.post("/setup")
    def setup_submit(request: Request, _c: Session = Depends(csrf_ok),
                     password: str = Form(""), confirm: str = Form(""),
                     setup_token: str = Form("")):
        if pw.exists():
            return redirect("/login")
        if not _setup_token_ok(setup_token):
            return _setup_locked(request)
        err = check_new_password(password, confirm)
        if err:
            return render(request, "setup.html", 400, title="Set up", error=err,
                          setup_token=setup_token)
        if not kdf(pw.create, password):
            return redirect("/login")
        log.info("dashboard: parent password set")
        if cfg.setup_token_file is not None:
            try:
                cfg.setup_token_file.unlink(missing_ok=True)
            except OSError:
                log.warning("dashboard: could not remove %s", cfg.setup_token_file)
        start_session(request, auth=True)
        return redirect("/")

    @app.get("/login")
    def login_page(request: Request, next: str = "/"):
        if not pw.exists():
            return redirect("/setup")
        if load_session(request).auth:
            return redirect(safe_next(next))
        return render(request, "login.html", title="Log in", next=safe_next(next))

    def _too_many(request: Request, wait: float, template: str, **ctx):
        mins = max(1, int(math.ceil(wait / 60)))
        resp = render(request, template, 429,
                      error=f"Too many wrong passwords. Try again in about {mins} min.", **ctx)
        resp.headers["Retry-After"] = str(int(math.ceil(wait)))
        return resp

    @app.post("/login")
    def login_submit(request: Request, _c: Session = Depends(csrf_ok),
                     password: str = Form(""), next: str = Form("/")):
        if not pw.exists():
            return redirect("/setup")
        nxt = safe_next(next)
        who = client_key(request)
        wait, token = limiter.reserve(who)  # counted before the slow check
        if wait > 0:
            return _too_many(request, wait, "login.html", title="Log in", next=nxt)
        if not kdf(pw.verify, password):
            log.warning("dashboard: failed login from %s", who)
            return render(request, "login.html", 401, title="Log in", next=nxt,
                          error="That password isn't right.")
        limiter.success(who, token)
        start_session(request, auth=True)
        return RedirectResponse(nxt, status_code=303)

    @app.post("/logout")
    def logout(request: Request, _c: Session = Depends(csrf_ok)):
        start_session(request, auth=False)
        return redirect("/login")

    # -- home -------------------------------------------------------------------------
    @app.get("/")
    def home(request: Request, _s: Session = Depends(authed)):
        return render(request, "home.html", active="/", title="Home", h=Q.home(store),
                      last_name=Q.safe(lambda: store.settings.child_last_name, "", "settings"),
                      sounds=Q.safe(lambda: Q.sounds(soundboard, phrases), None, "soundboard"))

    @app.get("/contact.vcf")
    def contact_card(_s: Session = Depends(authed)):
        number = Q.sync_info(store).phone_number
        if not number:
            raise _NotFound()
        s = store.settings
        return Response(_contact_card(number, s.child_name, s.child_last_name), media_type="text/vcard",
                        headers={"Content-Disposition": 'attachment; filename="contact.vcf"'})

    @app.post("/phone-card")
    def phone_card(_s: Session = Depends(authed_csrf), force: str = Form("")):
        from ..printer import render_phone_card

        number = Q.sync_info(store).phone_number
        if not number:
            return redirect("/", "not_found")
        if not force and store.is_quiet():
            return redirect("/", "print_quiet")
        img = render_phone_card(child_names(store.settings.child_name)["Child"], _fmt_phone(number))
        return redirect("/", "reprinted" if print_or_log(store, printer, img, "phone_card_failed",
                                                         lock=print_lock) else "print_failed")

    @app.get("/sound/{sound_id}")
    def sound(sound_id: str, _s: Session = Depends(authed)):
        sounds = Q.sounds(soundboard, phrases)
        clips = [s.clip for s in sounds] + [s.says[1] for s in sounds if s.says]
        clip = next((p for p in clips if Q.sound_id(p) == sound_id), None)
        if clip is None:
            raise _NotFound()
        return FileResponse(clip, media_type=Q.MEDIA_TYPES.get(clip.suffix.lower()),
                            headers={"Cache-Control": "private, no-cache"})

    @app.get("/card/{item_id}.png")
    def card(item_id: str, _s: Session = Depends(authed)):
        item = store.content.find(item_id)
        if item is None:
            raise _NotFound()
        out = io.BytesIO()
        try:
            card_image(store, item).save(out, "PNG")
        except Exception:
            log.exception("dashboard: cannot draw the card of %s", item_id)
            raise _NotFound() from None
        # The weather card changes with the units setting.
        cache = "no-cache" if item.kind is Kind.WEATHER else "max-age=3600"
        return Response(out.getvalue(), media_type="image/png",
                        headers={"Cache-Control": f"private, {cache}"})

    # -- approvals --------------------------------------------------------------------
    @app.get("/approvals")
    def approvals(request: Request, _s: Session = Depends(authed)):
        items = Q.safe(lambda: Q.pending_approvals(store), [], "approvals")
        holds = Q.safe(lambda: store.settings.holds, None, "settings")
        held = Q.safe(lambda: Q.held_messages(store), None, "held messages")
        some_callers = Q.safe(
            lambda: holds is not None and any(c.hold for c in effective(store.settings.phone_line).callers),
            False, "callers")
        return render(request, "approvals.html", active="/approvals", title="Approvals",
                      items=items, holds=holds, held=held, some_callers=some_callers)

    @app.post("/approvals/{item_id}/{action}")
    def approval_action(request: Request, item_id: str, action: str,
                        _s: Session = Depends(authed_csrf)):
        if action not in ("approve", "reject"):
            raise _NotFound()
        try:
            item = store.content.get(item_id)
        except StoreError:
            return redirect("/approvals", "not_found")
        if action == "approve":
            if item.safety.value == "failed":
                return redirect("/approvals", "error")
            item = store.content.approve(item_id)
            msg = "replaced" if item.superseded_at else "approved"
        else:
            store.content.reject(item_id)
            msg = "rejected"
        _log_event(f"dashboard_{action}", {"content_id": item_id, "kind": item.kind.value})
        return redirect("/approvals", msg)

    def _log_event(type_: str, payload: dict[str, Any]) -> None:
        try:
            store.events.append(type_, payload)
        except Exception:
            log.exception("dashboard: could not log %s", type_)

    # -- archive ----------------------------------------------------------------------
    @app.get("/archive")
    def archive(request: Request, kind: str = "story", day: str = "",
                _s: Session = Depends(authed)):
        if kind not in Q.ARCHIVE_KINDS:
            kind = "story"
        d = Q.parse_day(day)
        items = Q.safe(lambda: Q.archive(store, kind, d, cfg.archive_page_size), [], "archive")
        callers = {}
        if kind == "recordings":
            callers = Q.safe(lambda: Q.describe_messages(store, items), {}, "caller names")
        return render(request, "archive.html", active="/archive", title="Archive", kind=kind,
                      callers=callers,
                      kinds=Q.ARCHIVE_KINDS, content_kinds=Q.CONTENT_KINDS,
                      day=d.isoformat() if d else "", items=items)

    @app.get("/archive/item/{item_id}")
    def archive_item(request: Request, item_id: str, _s: Session = Depends(authed)):
        item = store.content.find(item_id)
        if item is None:
            raise _NotFound()
        return render(request, "item.html", active="/archive", title="Archive", item=item)

    @app.post("/archive/purge")
    def purge(request: Request, _s: Session = Depends(authed_csrf), target: str = Form(""),
              item_id: str = Form(""), confirm: str = Form("")):
        back_kind = "recordings" if target == "recording" else None
        if target == "content":
            item = store.content.find(item_id)
            if item is None:
                return redirect("/archive", "not_found")
            back_kind = item.kind.value
            if confirm.strip() != CONFIRM_WORD:
                return redirect(f"/archive/item/{quote(item_id)}", "purge_confirm")
            store.content.purge(item_id, confirm=True)
        elif target == "recording":
            rec = store.recordings.find(item_id)
            if rec is None:
                return redirect("/archive", "not_found", kind="recordings")
            if confirm.strip() != CONFIRM_WORD:
                return redirect("/archive", "purge_confirm", kind="recordings")
            if rec.slot is Slot.CHILD_USER and rec.status is not RecStatus.WITHHELD:
                # The cloud may already have it (pending or published): tell it
                # to withhold before the box forgets the message. If that
                # can't be queued, don't purge (the parent can retry).
                try:
                    withhold_recording(store, item_id)
                except Exception:
                    log.exception("dashboard: could not withhold %s before purging", item_id)
                    return redirect("/archive", "error", kind="recordings")
            store.recordings.purge(item_id, confirm=True)
        else:
            raise _NotFound()
        log.info("dashboard: purged %s %s", target, item_id)
        _log_event("dashboard_purge", {"target": target, "id": item_id})
        return redirect("/archive", "purged", kind=back_kind)

    # -- recordings -------------------------------------------------------------------
    @app.get("/recordings")
    def recordings(request: Request, _s: Session = Depends(authed)):
        child = Q.safe(lambda: Q.review_info(store, store.recordings.live(Slot.CHILD_USER)), None,
                       "child message")
        messages = Q.safe(lambda: Q.caller_messages(store), None, "caller messages")
        history = Q.safe(lambda: store.recordings.history(limit=200), [], "recording history")
        asked, waiting = Q.safe(lambda: Q.record_request(store), (None, False), "record request")
        return render(request, "recordings.html", active="/recordings", title="Recordings",
                      child=child, messages=messages, history=history,
                      callers=Q.safe(lambda: Q.describe_messages(store, history), {},
                                     "caller names"),
                      reply=Q.safe(lambda: Q.reply_name(store), "", "phone line"),  # None: nobody
                      asked=asked, waiting=waiting,
                      quiet=Q.safe(store.is_quiet, False, "quiet hours"),
                      withholds=Q.safe(lambda: Q.withhold_status(store), None, "withholds"))

    @app.post("/recordings/request")
    def request_recording(_s: Session = Depends(authed_csrf)):
        store.requests.add(RECORD_MESSAGE)
        return redirect("/recordings")

    @app.post("/recordings/{rec_id}/withhold")
    def withhold(request: Request, rec_id: str, _s: Session = Depends(authed_csrf)):
        if not _REC_ID.match(rec_id):
            return redirect("/recordings", "not_found")
        try:
            rec = withhold_recording(store, rec_id)
        except StoreError:
            return redirect("/recordings", "not_found")
        return redirect("/recordings",
                        "withheld_child" if rec.slot is Slot.CHILD_USER else "withheld_caller")

    @app.post("/recordings/{rec_id}/approve")
    def approve_message(rec_id: str, _s: Session = Depends(authed_csrf)):
        try:
            rec = store.recordings.approve(rec_id)
        except StoreError:
            return redirect("/approvals", "not_found")
        _log_event("dashboard_approve", {"rec_id": rec_id, "slot": rec.slot.value})
        shown = Q.safe(lambda: Q.describe_messages(store, [rec]), {}, "approved message").get(rec.id)
        replaced = rec.status is RecStatus.SUPERSEDED or (shown and shown.state == "replaced")
        return redirect("/approvals", "replaced_message" if replaced else "approved_message")

    @app.post("/recordings/{rec_id}/reject")
    def reject_message(rec_id: str, _s: Session = Depends(authed_csrf)):
        # One transaction, or another parent could approve it between the check and the withhold.
        with store.db.tx():
            rec = store.recordings.find(rec_id)
            if rec is None or rec.status is not RecStatus.HELD:
                return redirect("/approvals", "not_found")
            withhold_recording(store, rec_id)
        return redirect("/approvals", "rejected_message")

    # -- mood / stats -----------------------------------------------------------------
    def _days(v: str, default: int) -> int:
        try:
            return max(1, min(int(v), 366))
        except (TypeError, ValueError):
            return default

    @app.get("/mood")
    def mood(request: Request, days: str = "30", _s: Session = Depends(authed)):
        n = _days(days, 30)
        rows, summary = Q.safe(lambda: Q.mood_log(store, n), ([], []), "mood log")
        return render(request, "mood.html", active="/mood", title="Mood log", rows=rows,
                      summary=summary, days=n)

    @app.get("/stats")
    def stats(request: Request, days: str = "14", _s: Session = Depends(authed)):
        n = _days(days, 14)
        rows, cols = Q.safe(lambda: Q.stats(store, n), ([], []), "stats")
        return render(request, "stats.html", active="/stats", title="Stats", rows=rows,
                      cols=cols, days=n)

    # -- reprint ----------------------------------------------------------------------
    @app.get("/reprint")
    def reprint_page(request: Request, day: str = "", _s: Session = Depends(authed)):
        d = Q.parse_day(day)
        items = Q.safe(lambda: store.events.query("print", day_from=d, day_to=d, limit=100,
                                                  newest_first=True), [], "prints")
        quiet = Q.safe(store.is_quiet, False, "quiet hours")
        return render(request, "reprint.html", active="/reprint", title="Reprint", items=items,
                      day=d.isoformat() if d else "", quiet=quiet)

    @app.post("/reprint/{event_id}")
    def reprint(request: Request, event_id: int, _s: Session = Depends(authed_csrf),
                force: str = Form("")):
        msg = reprint_event(store, printer, event_id, force=bool(force), lock=print_lock)
        return redirect("/reprint", msg)

    # -- settings ---------------------------------------------------------------------
    def zones() -> list[str]:
        if not zones_cache:
            zones_cache.extend(sorted(zoneinfo.available_timezones()))
        return zones_cache

    def settings_form() -> dict[str, Any]:
        s = store.settings
        loc = s.location
        q = s.quiet_hours
        return {
            "quiet_start": q.start.strftime("%H:%M"), "quiet_end": q.end.strftime("%H:%M"),
            "timezone": s.timezone, "day_start": s.day_start.strftime("%H:%M"),
            "location_name": loc.name if loc else "",
            "location_lat": f"{loc.lat:g}" if loc else "",
            "location_lon": f"{loc.lon:g}" if loc else "",
            "units": s.units,
            **{f"hold_{k}": "1" if k in s.holds else "" for k in HOLD_KINDS},
            "rec_cap_s": f"{s.rec_cap_s:g}",
            "handset_volume": f"{s.handset_volume:g}", "speaker_volume": f"{s.speaker_volume:g}",
            "spend_cap_usd": f"{s.spend_cap_usd:g}",
            "review_delay_min": f"{s.review_delay_s / 60:g}",
            "child_name": "" if s.child_name == DEFAULT_CHILD_NAME else s.child_name,
            "child_last_name": s.child_last_name,
            "caregivers": "\n".join(s.caregivers),
            "friends": "\n".join(s.friends),
            "comfort_things": "\n".join(f"{t.name}: {t.what}" if t.what else t.name
                                        for t in s.comfort_things),
            "places": "\n".join(s.places),
        }

    def phone_form() -> dict[str, Any]:
        """The saved callers, or one empty row; a button adds more. Without a saved list
        nobody is chosen yet (None), so that Nobody is never picked by accident."""
        line = store.settings.phone_line
        rows = [(c.id, c.name, c.number, "1" if c.hold else "", str(c.per_day or ""))
                for c in line.callers] or [("",) * 5]
        reply = next((str(i) for i, c in enumerate(line.callers, 1)
                      if c.id == line.reply_contact), "" if line.callers else None)
        return {"rows": rows, "reply": reply, "seen": phone_line_fingerprint(line)}

    def render_settings(request: Request, form: dict[str, Any], errors: list[str],
                        status: int = 200, phone: dict[str, Any] | None = None,
                        unsaved: str = "", made: dict[str, Any] | None = None):
        """`unsaved` names the form that shows refused input: "settings" or "phone".
        `made` is a new private link to show: name, address, and whether it replaced one."""
        zl = zones()
        if form.get("timezone") and form["timezone"] not in zl:
            zl = [form["timezone"], *zl]
        return render(request, "settings.html", status, active="/settings", title="Settings",
                      f=form, errors=errors, zones=zl, phone=phone or phone_form(),
                      unsaved=unsaved, max_callers=MAX_CALLERS, max_per_day=MAX_PER_DAY,
                      made=made, saved={c.id: c for c in store.settings.phone_line.callers},
                      listener=store.settings.phone_line.reply_contact,
                      link_names=link_names(store.settings.phone_line),
                      sync=Q.safe(lambda: Q.sync_info(store), None, "sync status"),
                      unknown=Q.safe(lambda: Q.unknown_callers(store), None, "unknown callers"),
                      unknown_days=Q.UNKNOWN_CALLER_DAYS)

    def outdated_phone_line(request: Request):
        return render_settings(request, settings_form(), [
            "Phone line: the list was changed in another tab or on another device, so "
            "nothing was saved. The current list is shown below"], 400)

    @app.get("/settings")
    def settings_page(request: Request, _s: Session = Depends(authed)):
        return render_settings(request, settings_form(), [])

    @app.post("/settings")
    async def settings_submit(request: Request, _s: Session = Depends(authed_csrf)):
        form = {k: str(v) for k, v in (await request.form()).items() if k != "csrf_token"}
        values, errors = parse_settings_form(form)
        if not errors:
            try:
                before = store.settings.as_dict()
                store.settings.update(values)
                after = store.settings.as_dict()
                changed = sorted(k for k in after if before.get(k) != after.get(k))
                if changed:
                    _log_event("settings_changed", {"keys": changed})
                return redirect("/settings", "saved")
            except SettingsError as e:
                errors.append(str(e))
        shown = settings_form()
        shown.update({k: v for k, v in form.items() if k in shown})
        if "holds_shown" in form:
            shown.update({f"hold_{k}": form.get(f"hold_{k}", "") for k in HOLD_KINDS})
        return render_settings(request, shown, errors, 400, unsaved="settings")

    @app.post("/settings/phone-line")
    async def phone_line_submit(request: Request, _s: Session = Depends(authed_csrf)):
        form = await request.form()
        columns = [[str(v) for v in form.getlist(f"caller_{k}")]
                   for k in ("id", "name", "number", "hold", "per_day")]
        reply, seen = form.get("reply_contact"), str(form.get("phone_line_seen"))
        # Rows are matched by position, so with a field missing a name could end
        # up on someone else's number.
        if not columns[0] or len({len(c) for c in columns}) != 1:
            return render_settings(request, settings_form(), [
                "Phone line: the form arrived incomplete, so nothing was saved. "
                "Please try again"], 400)
        rows = list(zip(*columns))
        with store.db.tx():
            saved = store.settings.phone_line
            child = child_names(store.settings.child_name, Q.PANEL_CHILD)["child"]
            line, errors = parse_phone_form(rows, reply, saved, child)
            if line == saved:  # also the same form sent twice, however old its page is
                return redirect("/settings", "saved")
            outdated = seen != phone_line_fingerprint(saved)
            if not outdated and not errors:
                _keep_with_their_names(store, saved, line)
                store.settings.phone_line = line
                _log_event("settings_changed", {"keys": ["phone_line"]})
        if outdated:
            return outdated_phone_line(request)
        if errors:
            return render_settings(request, settings_form(),
                                   [f"Phone line: {e}" for e in errors], 400,
                                   phone={"rows": rows, "reply": reply, "seen": seen},
                                   unsaved="phone")
        # An empty list already stood for Grandma-La, so her name isn't new.
        known = {c.name for c in effective(saved).callers}
        new_names = any(c.name not in known for c in line.callers)
        if reply and line.callers and line.reply_contact is None:
            return redirect("/settings", "phone_line_no_listener")
        return redirect("/settings", "phone_line_new_names" if new_names else "phone_line_saved")

    @app.post("/settings/phone-line/{caller_id}/link")
    def private_link_submit(request: Request, caller_id: str, action: str = Form(""),
                            shown: str = Form(""), _s: Session = Depends(authed_csrf)):
        """`shown` is "on" if the row had a link when the page was opened."""
        if action not in ("create", "off"):
            raise _NotFound()
        page = Q.sync_info(store).message_page
        if action == "create" and not page:
            return redirect("/settings#phone-line")
        secret, link = new_link() if action == "create" else ("", None)
        with store.db.tx():
            line = store.settings.phone_line
            caller = line.caller(caller_id)
            if caller is None:
                return redirect("/settings", "not_found")
            if caller.link == link:
                return redirect("/settings", "link_off")
            outdated = (shown == "on") != (caller.link is not None)
            if not outdated:
                store.settings.phone_line = replace(line, callers=tuple(
                    replace(c, link=link) if c is caller else c for c in line.callers))
                _log_event("settings_changed", {"keys": ["phone_line"]})
        if outdated:
            return outdated_phone_line(request)
        if link is None:
            return redirect("/settings", "link_off")
        return render_settings(request, settings_form(), [], made={
            "name": link_names(line)[caller_id], "address": f"{page}#{secret}", "replaced": caller.link is not None})

    def claude_client() -> "ClaudeAPI":
        with claude_lock:
            if not claude_cache:
                claude_cache.append((claude_factory or _claude_from_env)())
            return claude_cache[0]

    @app.post("/settings/suggest-places")
    def suggest_places_submit(_s: Session = Depends(authed_csrf), town: str = Form("")):
        def error(status: int, message: str) -> JSONResponse:
            return JSONResponse({"error": message}, status_code=status)

        if not town.strip():
            loc = store.settings.location
            if loc is None:
                return error(400, "Type the town's name first.")
            town = loc.name
        if len(town) > 100 or town.splitlines() != [town]:
            return error(400, "Use a town name of at most 100 characters, on one line.")
        try:
            from ..content import SpendCapReached
            from ..content.places import suggest_places

            try:
                places = suggest_places(store, claude_client(), town.strip())
            except SpendCapReached:
                return error(409, "This month's spending limit is reached.")
            if places:
                return {"places": places}
            log.warning("dashboard: Claude suggested no usable places")
        except Exception as e:  # ClaudeError, a missing key or a missing package
            # Only the type: the message can hold the town or the key.
            log.warning("dashboard: place suggestions failed: %s", type(e).__name__)
        return error(502, "Couldn't get ideas right now. Try again later.")

    @app.post("/settings/password")
    def change_password(request: Request, _s: Session = Depends(authed_csrf),
                        current: str = Form(""), password: str = Form(""),
                        confirm: str = Form("")):
        who = client_key(request)
        wait, token = limiter.reserve(who)  # counted before the slow check
        if wait > 0:
            return render_settings(request, settings_form(),
                                   ["Too many wrong passwords. Try again later."], 429)
        if not kdf(pw.verify, current):
            return render_settings(request, settings_form(),
                                   ["Your current password isn't right."], 400)
        limiter.success(who, token)
        err = check_new_password(password, confirm)
        if err:
            return render_settings(request, settings_form(), [err], 400)
        kdf(pw.change, password)
        start_session(request, auth=True)
        log.info("dashboard: parent password changed")
        return redirect("/settings", "password_changed")

    # -- media ------------------------------------------------------------------------
    @app.get("/media/{rel:path}")
    def media(rel: str, _s: Session = Depends(authed)):
        path = resolve_media(store.media_dir, rel)
        return FileResponse(path, media_type=Q.MEDIA_TYPES[path.suffix.lower()],
                            headers={"Cache-Control": "private, max-age=3600",
                                     "Content-Disposition": "inline"})

    return app


# -- actions (also usable without HTTP) ---------------------------------------------


def withhold_recording(store: Store, rec_id: str):
    """Parent delete of a voice message. The child's message is withheld locally
    AND a control record requests that the cloud stop publication on sync: control/child_user/<rec_id>-withhold.json (docs/SYNC.md).
    Caller messages are withheld locally only. Raises StoreError if unknown."""
    rec = store.recordings.get(rec_id)
    with store.db.tx():
        rec = store.recordings.withhold(rec_id)
        if rec.slot is Slot.CHILD_USER:
            enqueue_withhold(store, rec_id)
        store.events.append(WITHHOLD_EVENT, {"rec_id": rec_id, "slot": rec.slot.value})
    log.info("dashboard: withheld %s %s", rec.slot.value, rec_id)
    return rec


def print_or_log(store: Store, printer: Any, img: Any, error_kind: str, *,
                 lock: "threading.Lock | None" = None, **payload: Any) -> bool:
    """Print `img`. A failure is logged as an "error" event and returns False."""
    try:
        with lock or contextlib.nullcontext():
            printer.print_image(img)
        return True
    except Exception as e:
        log.warning("dashboard: %s %s: %s", error_kind, payload, e)
        try:
            store.events.append("error", {"kind": error_kind, **payload,
                                          "error": f"{type(e).__name__}: {e}"[:300]})
        except Exception:
            log.exception("dashboard: could not log %s", error_kind)
        return False


def reprint_event(store: Store, printer: Any, event_id: int, *, force: bool = False,
                  lock: "threading.Lock | None" = None) -> str:
    """Reprint the archived PNG of a print event. Returns a FLASH code.
    Reprints never touch daily print state; the reprint is archived as its
    own print event (reprint=True)."""
    from PIL import Image

    try:
        ev = store.events.get(int(event_id))
    except (StoreError, ValueError, TypeError):
        return "not_found"
    if ev.type != "print" or not ev.media:
        return "not_found"
    if not force and store.is_quiet():
        return "print_quiet"
    try:
        data = store.media_path(ev.media).read_bytes()
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:
        log.exception("dashboard: cannot load print image %s", ev.media)
        return "print_missing"
    if not print_or_log(store, printer, img, "reprint_failed", lock=lock, event_id=ev.id):
        return "print_failed"
    try:
        extra = {"source_event": ev.id}
        for k in ("letter", "mood"):
            if k in ev.payload:
                extra[k] = ev.payload[k]
        store.events.record_print(str(ev.payload.get("item") or "print"), data, reprint=True,
                                  content_id=ev.payload.get("content_id"), extra=extra)
    except Exception:
        log.exception("dashboard: reprint printed but could not be archived")
        return "print_unlogged"
    return "reprinted"


SETTINGS_LABELS = {
    "quiet_hours": "Quiet hours", "timezone": "Time zone", "day_start": "Day start",
    "location": "Weather location", "units": "Weather units", "rec_cap_s": "Recording cap",
    "handset_volume": "Handset volume", "speaker_volume": "Speaker volume",
    "spend_cap_usd": "Spend cap", "review_delay_s": "Review delay",
    "child_name": "Child's name", "child_last_name": "Child's last name",
    "holds": "Parental controls", "caregivers": "Caregivers", "friends": "Friends",
    "comfort_things": "Comfort things", "places": "Places",
}


def parse_settings_form(form: dict[str, str]) -> tuple[dict[str, Any], list[str]]:
    """Turn the settings form into store values. Each value is validated with
    the store's own setting specs, so the rules (e.g. rec cap 1..300 s) live
    in one place. Returns (values, error messages)."""
    errors: list[str] = []
    values: dict[str, Any] = {}

    def g(name: str) -> str:
        return (form.get(name) or "").strip()

    def number(name: str, label: str) -> float | None:
        raw = g(name)
        try:
            f = float(raw)
        except ValueError:
            errors.append(f"{label}: enter a number.")
            return None
        if not math.isfinite(f):
            errors.append(f"{label}: enter a number.")
            return None
        return f

    raw: dict[str, Any] = {
        "quiet_hours": {"start": g("quiet_start"), "end": g("quiet_end")},
        "timezone": g("timezone"),
        "day_start": g("day_start"),
        "child_name": g("child_name") or (DEFAULT_CHILD_NAME if "child_name" in form else ""),
    }
    for key in ("rec_cap_s", "handset_volume", "speaker_volume", "spend_cap_usd"):
        if key.endswith("_volume") and key not in form:
            continue  # a page opened before these fields existed: keep what is saved
        v = number(key, SETTINGS_LABELS[key])
        if v is not None:
            raw[key] = v
    minutes = number("review_delay_min", "Review delay")
    if minutes is not None:
        raw["review_delay_s"] = int(round(minutes * 60))
    name, lat, lon = g("location_name"), g("location_lat"), g("location_lon")
    if not (name or lat or lon):
        raw["location"] = None
    else:
        la = number("location_lat", "Latitude")
        lo = number("location_lon", "Longitude")
        if la is not None and lo is not None:
            raw["location"] = {"name": name, "lat": la, "lon": lo}
    # A page opened before these fields existed doesn't send them: keep what is saved.
    # Every line is passed on, so the store's "entry 3" is the third line.
    for key in ("units", "child_last_name"):
        if key in form:
            raw[key] = form[key]
    if "holds_shown" in form:
        raw["holds"] = [k for k in HOLD_KINDS if f"hold_{k}" in form]
    for key in ("caregivers", "friends", "places"):
        if key in form:
            raw[key] = form[key].splitlines()
    comfort_lines: list[int] = []  # line number of each entry: blank lines aren't entries
    if "comfort_things" in form:
        raw["comfort_things"] = []
        for lineno, line in enumerate(form["comfort_things"].splitlines(), 1):
            if line.strip():
                thing, _, what = line.partition(":")
                raw["comfort_things"].append({"name": thing, "what": what})
                comfort_lines.append(lineno)
    for key, v in raw.items():
        try:
            values[key] = SPECS[key].parse(v)
        except (SettingsError, ValueError, TypeError) as e:
            message = re.sub(r"^entry (\d+)", lambda m: "line " + (
                str(comfort_lines[int(m[1]) - 1]) if key == "comfort_things" else m[1]), str(e))
            errors.append(f"{SETTINGS_LABELS.get(key, key)}: {message}")
    return values, errors


def link_names(line: PhoneLine) -> dict[str, str]:
    """Each caller's name by id; with a name used twice, also their number in the list."""
    names = [c.name for c in line.callers]
    return {c.id: f"{c.name} (caller {i})" if names.count(c.name) > 1 else c.name
            for i, c in enumerate(line.callers, 1)}


def phone_line_fingerprint(line: PhoneLine) -> str:
    """Changes with the list: tells whether a page was opened before the last change."""
    return hashlib.sha256(json.dumps(dump_phone_line(line)).encode()).hexdigest()


def _with_saved_ids(callers: tuple[Caller, ...], posted: list[str],
                    saved: PhoneLine) -> tuple[Caller, ...]:
    """Give each caller the id and private link of the saved person they are; the
    others keep their new id. A new name is a new person, so the messages and the
    link stay with the old name. The same name is the same person in their own row,
    whatever the number, and in another row with the same number. Without a number
    that other row must be a saved one. A saved person is given out once."""
    unused = {c.id: c for c in saved.callers}
    ids = set(unused)
    out = list(callers)
    rules: tuple[Callable[[Caller, str, Caller], bool], ...] = (
        lambda c, cid, old: cid == old.id,
        lambda c, cid, old: c.number == old.number and (c.number != "" or cid in ids),
    )
    for rule in rules:
        for i, (c, cid) in enumerate(zip(callers, posted, strict=True)):
            old = next((o for o in unused.values() if c.name == o.name and rule(c, cid, o)), None)
            if old and out[i] is c:
                del unused[old.id]
                out[i] = replace(c, id=old.id, link=old.link)
    return tuple(out)


def _keep_with_their_names(store: Store, saved: PhoneLine, line: PhoneLine) -> None:
    """Call with `line` replacing `saved`: messages stay with whom they are from or for."""
    store.recordings.assign_old(saved)
    for c in saved.callers:
        if line.caller(c.id) is None:
            store.recordings.keep_name(c)
    was, now = effective(saved), effective(line)
    for rec_id in store.recordings.not_for(was.caller(was.reply_contact), now.caller(now.reply_contact)):
        withhold_recording(store, rec_id)


def parse_phone_form(rows: list[tuple[str, str, str, str, str]], reply: str | None,
                     saved: PhoneLine, child: str) -> tuple[PhoneLine | None, list[str]]:
    """Turn the (id, name, number, hold, per_day) rows into a phone line; `reply` is a row's
    position counted from 1, or "" for nobody. Empty rows are dropped, and with
    no callers left the choice doesn't matter. Returns (line, error messages);
    the errors count rows as the page does and never quote a number."""
    errors: list[str] = []
    filled = [(pos, row) for pos, row in enumerate(rows, 1) if row[1].strip() or row[2].strip()]
    if not filled:
        return PhoneLine((), None), []
    limits: list[int | None] = []
    for pos, (_, name, _, _, per_day) in filled:
        if not name.strip():
            errors.append(f"Caller {pos}: add a name")
        text = per_day.strip()
        limit = int(text) if re.fullmatch(r"[0-9]{1,2}", text) else None
        if text and not (limit and limit <= MAX_PER_DAY):
            errors.append(f"Caller {pos}: messages per day must be 1 to {MAX_PER_DAY}, or empty")
        limits.append(limit)
    positions = [str(pos) for pos, _ in filled]
    if reply not in ("", *positions):
        if reply in map(str, range(1, len(rows) + 1)):
            errors.append(f"Caller {reply} is chosen for {child}'s messages, but that row is "
                          "empty. Choose someone else, or Nobody.")
        else:
            errors.append(f"choose who hears {child}'s messages, or Nobody")
    if errors:
        return None, errors
    try:
        callers = parse_phone_line({"reply_contact": None, "callers": [
            {"id": new_caller_id(), "name": name, "number": number.strip(), "hold": hold == "1",
             "per_day": limit}
            for (_, (_, name, number, hold, _)), limit in zip(filled, limits)]}).callers
    except SettingsError as e:
        return None, [re.sub(r"^caller (\d+)", lambda m: f"Caller {positions[int(m[1]) - 1]}",
                             str(e))]
    posted = [row[0] for _, row in filled]
    callers = _with_saved_ids(callers, posted, saved)
    if not reply:
        return PhoneLine(callers, None), []
    n = positions.index(reply)
    # The choice was made for the old name: the new person must not inherit it.
    new_person = posted[n] == saved.reply_contact != callers[n].id
    return PhoneLine(callers, None if new_person else callers[n].id), []
