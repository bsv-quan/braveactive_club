"""Authentication endpoints: register, login, logout, me, forgot/reset password."""

import base64
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, unquote, urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, File, Request, Response, UploadFile
from starlette.responses import RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import SESSION_COOKIE, DbSession, OptionalAuth, RequiredAuth
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.rate_limit import rate_limit
from app.core.security import csrf_token_for, decrypt_sso_secret, encrypt_sso_secret, hash_token, safe_equals
from app.models import ErpStaffIdentity, PendingSsoMigration, SsoAuthorization, User, UserSession
from app.schemas.auth import (
    ForgotPasswordRequest,
    EmailCheckOut,
    EmailCheckRequest,
    ChangePasswordRequest,
    LoginRequest,
    LogoutOut,
    MessageOut,
    ProfileUpdate,
    SessionOut,
    UserOut,
    CORPORATE_EMAIL_DOMAINS,
)
from app.services import auth as auth_service, notifications
from app.services.realtime import manager, publish_to_user
from app.services import uploads

router = APIRouter(prefix="/auth", tags=["auth"])
logger = logging.getLogger("app.auth.sso")
SSO_FLOW_COOKIE = "ba_sso_flow"
SSO_FORCE_LOGIN_COOKIE = "ba_sso_force_login"
SSO_MIGRATION_COOKIE = "ba_sso_migration"


def _safe_next_path(value: str | None) -> str:
    if not value or any(ord(char) < 32 for char in value):
        return "/"
    try:
        parsed = urlsplit(value)
        path = unquote(parsed.path)
    except ValueError:
        return "/"
    if (
        parsed.scheme
        or parsed.netloc
        or not path.startswith("/")
        or path.startswith("//")
        or "\\" in path
        or any(segment in {".", ".."} for segment in path.split("/"))
    ):
        return "/"
    allowed_roots = {
        "/activities",
        "/admin",
        "/badminton",
        "/change-password",
        "/community",
        "/games",
        "/notifications",
        "/profile",
        "/training",
        "/movement",
    }
    if path == "/" or any(path == root or path.startswith(f"{root}/") for root in allowed_roots):
        return path
    return "/"


def _sso_error_redirect(next_path: str, reason: str = "failed", *, clear_flow: bool = False) -> RedirectResponse:
    response = RedirectResponse(
        f"/login?sso_error={quote(reason, safe='')}&next={quote(_safe_next_path(next_path), safe='')}",
        status_code=303,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )
    if clear_flow:
        response.delete_cookie(SSO_FLOW_COOKIE, path="/")
    return response


def _sso_global_logout_url() -> str:
    settings = get_settings()
    return (
        f"{settings.erp_public_url.rstrip('/')}/oauth/sso-logout?"
        + urlencode(
            {
                "client_id": settings.sso_client_id,
                "app_return": f"{settings.app_public_url.rstrip('/')}/community",
            }
        )
    )


async def _revoke_sso_token(db: AsyncSession, session_token: str) -> bool:
    settings = get_settings()
    session = await db.scalar(
        select(UserSession).where(UserSession.token_hash == hash_token(session_token))
    )
    if not session or not session.sso_access_token:
        return False

    access_token = decrypt_sso_secret(session.sso_access_token)

    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            revoke_response = await client.post(
                f"{settings.erp_internal_url.rstrip('/')}/oauth/logout",
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
        if revoke_response.status_code not in (200, 204):
            logger.warning("ERP token revocation returned status=%s.", revoke_response.status_code)
    except httpx.HTTPError:
        logger.warning("Could not revoke ERP token during logout.")
    return True


def _session_payload(user, token: str) -> SessionOut:
    return SessionOut(user=UserOut.model_validate(user), csrf_token=csrf_token_for(token))


def _is_company_email(email: str) -> bool:
    return email.rsplit("@", 1)[-1].lower() in CORPORATE_EMAIL_DOMAINS


def _set_session_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_ttl_days * 86400,
        httponly=True,  # not readable by JavaScript
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


@router.get("/sso/status")
async def sso_status():
    return {"enabled": get_settings().sso_enabled}


@router.get(
    "/sso/login",
    dependencies=[Depends(rate_limit("sso-login", 10, 60))],
)
async def sso_login(request: Request, db: DbSession, next: str | None = None):
    settings = get_settings()
    if not settings.sso_enabled:
        return _sso_error_redirect("/", "config_missing")

    next_path = _safe_next_path(next)
    old_flow_cookie = request.cookies.get(SSO_FLOW_COOKIE)
    if old_flow_cookie:
        await db.execute(
            delete(SsoAuthorization).where(SsoAuthorization.flow_cookie_hash == hash_token(old_flow_cookie))
        )
        await db.commit()

    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            check_response = await client.post(
                f"{settings.erp_internal_url.rstrip('/')}/oauth/client-check",
                data={
                    "client_id": settings.sso_client_id,
                    "client_secret": settings.sso_client_secret,
                    "redirect_uri": settings.sso_redirect_uri,
                },
                headers={"Accept": "application/json"},
            )
            check_response.raise_for_status()
            check_result = check_response.json()
        if not isinstance(check_result, dict):
            logger.warning("ERP client check returned an invalid response.")
            return _sso_error_redirect(next_path, clear_flow=True)
        sso_check = check_result.get("sso_check")
        if (
            check_result.get("ready") is False
            or not isinstance(sso_check, str)
            or not sso_check.strip()
        ):
            logger.warning("ERP client check did not approve the SSO client.")
            return _sso_error_redirect(next_path, "client_denied", clear_flow=True)
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 403:
            logger.warning("ERP denied this SSO client.")
            return _sso_error_redirect(next_path, "client_denied", clear_flow=True)
        logger.warning("ERP client check request failed.")
        return _sso_error_redirect(next_path, clear_flow=True)
    except (httpx.HTTPError, ValueError):
        logger.warning("ERP client check request failed.")
        return _sso_error_redirect(next_path, clear_flow=True)

    state = secrets.token_urlsafe(32)
    flow_cookie = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    code_challenge = base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest()).rstrip(b"=").decode()
    db.add(
        SsoAuthorization(
            state_hash=hash_token(state),
            flow_cookie_hash=hash_token(flow_cookie),
            code_verifier=encrypt_sso_secret(code_verifier),
            next_path=next_path,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
    )
    await db.execute(delete(SsoAuthorization).where(SsoAuthorization.expires_at <= datetime.now(timezone.utc)))
    await db.commit()
    authorize_params = urlencode(
        {
            "response_type": "code",
            "client_id": settings.sso_client_id,
            "redirect_uri": settings.sso_redirect_uri,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "sso_check": sso_check,
            "scope": "",
            "app_return": settings.app_public_url,
        }
    )
    if request.query_params.get("force") == "1" or request.cookies.get(SSO_FORCE_LOGIN_COOKIE) == "1":
        authorize_params += "&" + urlencode({"prompt": "login"})
    redirect = RedirectResponse(
        f"{settings.erp_public_url.rstrip('/')}/oauth/authorize?{authorize_params}",
        status_code=302,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )
    redirect.set_cookie(
        SSO_FLOW_COOKIE,
        flow_cookie,
        max_age=600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    return redirect


@router.get("/sso/callback")
async def sso_callback(request: Request, db: DbSession):
    settings = get_settings()
    if not settings.sso_enabled:
        return _sso_error_redirect("/", "config_missing", clear_flow=True)

    state = request.query_params.get("state", "")
    code = request.query_params.get("code", "")
    flow_cookie = request.cookies.get(SSO_FLOW_COOKIE, "")
    authorization = None
    state_matches = False
    next_path = "/"
    code_verifier = ""
    if flow_cookie:
        authorization = await db.scalar(
            select(SsoAuthorization)
            .where(SsoAuthorization.flow_cookie_hash == hash_token(flow_cookie))
            .with_for_update()
        )
    if authorization:
        next_path = _safe_next_path(authorization.next_path)
        state_matches = bool(state) and safe_equals(hash_token(state), authorization.state_hash)
        if state_matches and authorization.expires_at > datetime.now(timezone.utc):
            code_verifier = decrypt_sso_secret(authorization.code_verifier)
        await db.delete(authorization)
        await db.commit()
    if not state_matches or not code_verifier:
        return _sso_error_redirect(next_path, clear_flow=True)
    if not code or request.query_params.get("error"):
        logger.warning("ERP OAuth authorization was cancelled or denied.")
        return _sso_error_redirect(next_path, "cancelled", clear_flow=True)

    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            token_response = await client.post(
                f"{settings.erp_internal_url.rstrip('/')}/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "client_id": settings.sso_client_id,
                    "client_secret": settings.sso_client_secret,
                    "redirect_uri": settings.sso_redirect_uri,
                    "code": code,
                    "code_verifier": code_verifier,
                },
                headers={"Accept": "application/json"},
            )
            token_response.raise_for_status()
            token_data = token_response.json()
            if not isinstance(token_data, dict):
                logger.warning("ERP token endpoint returned an invalid response.")
                return _sso_error_redirect(next_path, clear_flow=True)
            access_token = token_data.get("access_token")
            if not isinstance(access_token, str) or not access_token:
                logger.warning("ERP token response did not contain an access token.")
                return _sso_error_redirect(next_path, clear_flow=True)
            user_response = await client.get(
                f"{settings.erp_internal_url.rstrip('/')}/api/oauth/user",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
            )
            if user_response.status_code == 403:
                return _sso_error_redirect(next_path, "staff_inactive", clear_flow=True)
            user_response.raise_for_status()
            staff = user_response.json()
    except (httpx.HTTPError, ValueError):
        logger.warning("ERP OAuth callback exchange or staff lookup failed.")
        return _sso_error_redirect(next_path, clear_flow=True)

    if not isinstance(staff, dict):
        logger.warning("ERP staff endpoint returned an invalid response.")
        return _sso_error_redirect(next_path, clear_flow=True)
    subject = staff.get("sub")
    email = staff.get("email")
    name = staff.get("name")
    if (
        not isinstance(subject, str)
        or not subject
        or len(subject) > 160
        or not isinstance(email, str)
        or len(email) > 254
        or "@" not in email
        or any(char.isspace() for char in email)
        or not isinstance(name, str)
    ):
        logger.warning("ERP staff response is missing required identity fields.")
        return _sso_error_redirect(next_path, clear_flow=True)
    refresh_token = token_data.get("refresh_token")
    if refresh_token is not None and not isinstance(refresh_token, str):
        return _sso_error_redirect(next_path, clear_flow=True)
    expires_in = token_data.get("expires_in")
    if (
        not isinstance(expires_in, (int, float))
        or isinstance(expires_in, bool)
        or expires_in <= 0
    ):
        return _sso_error_redirect(next_path, clear_flow=True)
    email = auth_service.normalize_email(email)
    display_name = auth_service.sso_display_name(name, email)
    identity = await db.scalar(select(ErpStaffIdentity).where(ErpStaffIdentity.staff_id == subject))
    existing_user = (
        await db.get(User, identity.user_id)
        if identity
        else await db.scalar(select(User).where(User.email == email))
    )
    needs_confirmation = bool(existing_user and (not identity or not existing_user.sso_only))
    if needs_confirmation:
        if (
            not existing_user.is_active
            or existing_user.must_change_password
            or (existing_user.locked_until and existing_user.locked_until > datetime.now(timezone.utc))
            or (not identity and not settings.sso_allow_email_linking)
        ):
            return _sso_error_redirect(next_path, "account_unavailable", clear_flow=True)
        if not identity and await db.scalar(
            select(ErpStaffIdentity).where(ErpStaffIdentity.user_id == existing_user.id)
        ):
            return _sso_error_redirect(next_path, "account_unavailable", clear_flow=True)
        migration_cookie = secrets.token_urlsafe(32)
        old_migration_cookie = request.cookies.get(SSO_MIGRATION_COOKIE)
        if old_migration_cookie:
            await db.execute(
                delete(PendingSsoMigration).where(
                    PendingSsoMigration.flow_cookie_hash == hash_token(old_migration_cookie)
                )
            )
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
        await db.execute(delete(PendingSsoMigration).where(PendingSsoMigration.expires_at <= datetime.now(timezone.utc)))
        db.add(
            PendingSsoMigration(
                flow_cookie_hash=hash_token(migration_cookie),
                user_id=existing_user.id,
                staff_id=subject,
                access_token=encrypt_sso_secret(access_token),
                refresh_token=encrypt_sso_secret(refresh_token) if refresh_token else None,
                access_expires_at=datetime.now(timezone.utc) + timedelta(seconds=expires_in),
                next_path=next_path,
                user_agent=request.headers.get("user-agent"),
                expires_at=expires_at,
            )
        )
        await db.commit()
        redirect = RedirectResponse(
            f"/login?sso_migration=required&next={quote(next_path, safe='')}",
            status_code=303,
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )
        redirect.set_cookie(
            SSO_MIGRATION_COOKIE,
            migration_cookie,
            max_age=600,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="lax",
            path="/",
        )
        redirect.delete_cookie(SSO_FLOW_COOKIE, path="/")
        redirect.delete_cookie(SSO_FORCE_LOGIN_COOKIE, path="/")
        return redirect

    try:
        user = await auth_service.get_or_create_sso_user(db, subject, email, display_name)
    except AppError as error:
        logger.warning("ERP staff identity could not be linked to an active member.")
        reason = "account_unavailable" if error.status_code == 403 else "failed"
        return _sso_error_redirect(next_path, reason, clear_flow=True)

    session_token = await auth_service.create_session(
        db,
        user,
        request.headers.get("user-agent"),
        sso_access_token=access_token,
        sso_refresh_token=refresh_token,
        sso_access_expires_at=datetime.now(timezone.utc) + timedelta(seconds=expires_in),
    )
    redirect = RedirectResponse(next_path, status_code=303)
    _set_session_cookie(redirect, session_token)
    redirect.delete_cookie(SSO_FLOW_COOKIE, path="/")
    redirect.delete_cookie(SSO_FORCE_LOGIN_COOKIE, path="/")
    redirect.headers["Cache-Control"] = "no-store"
    redirect.headers["Pragma"] = "no-cache"
    logger.info("ERP SSO login succeeded user_id=%s", user.id)
    return redirect


@router.post("/sso/migration/confirm", response_model=SessionOut)
async def confirm_sso_migration(request: Request, response: Response, db: DbSession):
    migration_cookie = request.cookies.get(SSO_MIGRATION_COOKIE, "")
    if not migration_cookie:
        raise AppError("Yêu cầu chuyển tài khoản đã hết hạn. Vui lòng đăng nhập ERP lại.", 400)
    user, session_token = await auth_service.complete_sso_migration(db, hash_token(migration_cookie))
    _set_session_cookie(response, session_token)
    response.delete_cookie(SSO_MIGRATION_COOKIE, path="/")
    logger.info("ERP SSO account migration confirmed user_id=%s", user.id)
    return _session_payload(user, session_token)


@router.post("/sso/migration/cancel", response_model=MessageOut)
async def cancel_sso_migration(request: Request, response: Response, db: DbSession):
    migration_cookie = request.cookies.get(SSO_MIGRATION_COOKIE, "")
    if migration_cookie:
        await db.execute(
            delete(PendingSsoMigration).where(
                PendingSsoMigration.flow_cookie_hash == hash_token(migration_cookie)
            )
        )
        await db.commit()
    response.delete_cookie(SSO_MIGRATION_COOKIE, path="/")
    return MessageOut(message="Yêu cầu chuyển tài khoản đã được hủy.")


@router.post("/check-email", response_model=EmailCheckOut, dependencies=[Depends(rate_limit("email-check", 20, 60))])
async def check_email(body: EmailCheckRequest):
    return EmailCheckOut(allowed=_is_company_email(str(body.email)))


@router.post("/register", dependencies=[Depends(rate_limit("register", 10, 3600))])
async def register():
    raise AppError("Đăng ký công khai đã tắt. Vui lòng liên hệ quản trị viên.", 404)


@router.post("/login", response_model=SessionOut, dependencies=[Depends(rate_limit("login", 10, 60))])
async def login(body: LoginRequest, request: Request, response: Response, db: DbSession):
    user = await auth_service.authenticate(db, body.email, body.password)
    token = await auth_service.create_session(db, user, request.headers.get("user-agent"))
    _set_session_cookie(response, token)
    return _session_payload(user, token)


@router.post("/logout", response_model=LogoutOut)
async def logout(response: Response, auth: OptionalAuth, db: DbSession):
    redirect_url = None
    if auth:
        if await _revoke_sso_token(db, auth.session_token):
            redirect_url = _sso_global_logout_url()
        await auth_service.destroy_session(db, auth.session_token)
        await manager.invalidate_session(hash_token(auth.session_token))
    response.delete_cookie(SESSION_COOKIE, path="/")
    if redirect_url:
        response.set_cookie(
            SSO_FORCE_LOGIN_COOKIE,
            "1",
            max_age=86400,
            httponly=True,
            secure=get_settings().cookie_secure,
            samesite="lax",
            path="/",
        )
    return LogoutOut(message="Đã đăng xuất.", redirect_url=redirect_url)


@router.get("/me", response_model=SessionOut)
async def me(auth: OptionalAuth):
    """Return the current user (or ``user: null`` for guests) plus the CSRF token."""
    if not auth:
        return SessionOut(user=None)
    return _session_payload(auth.user, auth.session_token)


@router.patch("/profile", response_model=SessionOut)
async def update_profile(body: ProfileUpdate, auth: RequiredAuth, db: DbSession):
    if auth.user.must_change_password:
        raise AppError("Đổi mật khẩu tạm thời trước khi tiếp tục.", 403)
    auth.user.display_name = body.display_name
    await db.commit()
    await db.refresh(auth.user)
    return _session_payload(auth.user, auth.session_token)


@router.put("/avatar", response_model=SessionOut)
async def upload_avatar(
    auth: RequiredAuth,
    db: DbSession,
    image: UploadFile = File(...),
):
    if auth.user.must_change_password:
        raise AppError("Đổi mật khẩu tạm thời trước khi tiếp tục.", 403)
    new_name = await uploads.save_image(image)
    old_name = auth.user.avatar_name
    try:
        auth.user.avatar_name = new_name
        await db.commit()
        await db.refresh(auth.user)
    except Exception:
        uploads.delete_image(new_name)
        raise
    uploads.delete_image(old_name)
    return _session_payload(auth.user, auth.session_token)


@router.delete("/avatar", response_model=SessionOut)
async def delete_avatar(auth: RequiredAuth, db: DbSession):
    if auth.user.must_change_password:
        raise AppError("Đổi mật khẩu tạm thời trước khi tiếp tục.", 403)
    old_name = auth.user.avatar_name
    auth.user.avatar_name = None
    await db.commit()
    await db.refresh(auth.user)
    uploads.delete_image(old_name)
    return _session_payload(auth.user, auth.session_token)


@router.post("/change-password", response_model=SessionOut)
async def change_password(body: ChangePasswordRequest, auth: RequiredAuth, db: DbSession):
    if not auth.user.must_change_password:
        raise AppError("Không có mật khẩu tạm thời cần thay đổi.", 400)
    await auth_service.change_password(db, auth.user, body.password)
    return _session_payload(auth.user, auth.session_token)


@router.post("/forgot-password", response_model=MessageOut, dependencies=[Depends(rate_limit("forgot", 5, 900))])
async def forgot_password(body: ForgotPasswordRequest, db: DbSession):
    display_name = await auth_service.request_password_reset(db, body.email)
    if display_name is not None:
        recipients = await notifications.notify_admins_pending_request(
            db, display_name, str(body.email), "reset"
        )
        for recipient_id, unread_count in recipients:
            await publish_to_user(str(recipient_id), "notification.created", unreadCount=unread_count)
    # Same answer whether or not the email exists.
    return MessageOut(message="Nếu tài khoản tồn tại, yêu cầu đã được gửi để quản trị viên xem xét.")
