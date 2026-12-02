"""Authentication service: registration, login, sessions and password reset."""

import re
import secrets
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.rate_limit import enforce_limit
from app.core.security import (
    decrypt_sso_secret,
    encrypt_sso_secret,
    hash_password,
    hash_token,
    needs_rehash,
    new_token,
    verify_password,
)
from app.models import AccountRequest, ErpStaffIdentity, User, UserSession

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15
INVALID_CREDENTIALS = "Email hoặc mật khẩu không đúng."


def now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_email(email: str) -> str:
    return email.strip().lower()


async def register_user(db: AsyncSession, email: str, display_name: str) -> bool:
    """Queue an account request without disclosing whether the email is registered."""
    email = normalize_email(email)
    enforce_limit(f"account-request:register:{hash_token(email)}", 5, 900)
    if not await db.scalar(select(User.id).where(User.email == email)):
        inserted = await db.scalar(
            pg_insert(AccountRequest)
            .values(email=email, purpose="register", display_name=display_name)
            .on_conflict_do_nothing(constraint="uq_account_requests_email_purpose")
            .returning(AccountRequest.id)
        )
        await db.commit()
        return inserted is not None
    return False


async def authenticate(db: AsyncSession, email: str, password: str) -> User:
    """Verify credentials with brute-force lockout; errors never reveal which part failed."""
    user = await db.scalar(select(User).where(User.email == normalize_email(email)))
    if user and user.sso_only:
        verify_password(password, None)
        raise AppError(INVALID_CREDENTIALS, 401)
    if user and user.locked_until and user.locked_until > now():
        raise AppError("Tài khoản tạm thời bị khóa do đăng nhập sai nhiều lần. Vui lòng thử lại sau.", 429)

    valid = verify_password(password, user.password_hash if user else None)
    if not user or not valid or not user.is_active:
        if user:
            user.failed_logins += 1
            if user.failed_logins >= MAX_FAILED_LOGINS:
                user.locked_until = now() + timedelta(minutes=LOCK_MINUTES)
                user.failed_logins = 0
            await db.commit()
        raise AppError(INVALID_CREDENTIALS, 401)

    user.failed_logins = 0
    user.locked_until = None
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    await db.commit()
    return user


async def get_or_create_sso_user(db: AsyncSession, subject: str, email: str, display_name: str) -> User:
    """Resolve an ERP identity and migrate confirmed matching local accounts to SSO-only."""
    email = normalize_email(email)
    identity = await db.scalar(select(ErpStaffIdentity).where(ErpStaffIdentity.staff_id == subject))
    if identity:
        user = await db.get(User, identity.user_id)
        if not user or not user.is_active or user.must_change_password or (
            user.locked_until and user.locked_until > now()
        ):
            raise AppError("Tài khoản này hiện không được phép đăng nhập.", 403)
        if not user.sso_only:
            raise AppError("Cần xác nhận chuyển tài khoản sang đăng nhập SSO.", 409)
        return user

    user = await db.scalar(select(User).where(User.email == email))
    if user:
        if (
            not get_settings().sso_allow_email_linking
            or not user.is_active
            or user.must_change_password
            or (user.locked_until and user.locked_until > now())
        ):
            raise AppError("Tài khoản này hiện không được phép đăng nhập.", 403)
        raise AppError("Cần xác nhận chuyển tài khoản sang đăng nhập SSO.", 409)

    pending_registration = await db.scalar(
        select(AccountRequest.id).where(AccountRequest.email == email, AccountRequest.purpose == "register")
    )
    if pending_registration:
        raise AppError("Tài khoản đang chờ quản trị viên phê duyệt.", 403)

    try:
        async with db.begin_nested():
            user = User(
                email=email,
                display_name=display_name,
                password_hash=hash_password(secrets.token_urlsafe(48)),
                role="user",
                is_active=True,
                must_change_password=False,
                sso_only=True,
                failed_logins=0,
            )
            db.add(user)
            await db.flush()
            db.add(ErpStaffIdentity(user_id=user.id, staff_id=subject))
            await db.flush()
    except IntegrityError as error:
        await db.rollback()
        raise AppError("Không thể tạo liên kết tài khoản SSO.", 409) from error
    await db.execute(
        delete(AccountRequest).where(
            AccountRequest.email == email,
            AccountRequest.purpose == "register",
        )
    )
    await db.commit()
    return user


async def complete_sso_migration(
    db: AsyncSession,
    flow_cookie_hash: str,
) -> tuple[User, str]:
    """Consume a confirmed pending migration and establish a fresh ERP-backed session."""
    from app.models import PendingSsoMigration

    pending = await db.scalar(
        select(PendingSsoMigration)
        .where(PendingSsoMigration.flow_cookie_hash == flow_cookie_hash)
        .with_for_update()
    )
    if not pending or pending.expires_at <= now():
        if pending:
            await db.delete(pending)
            await db.commit()
        raise AppError("Yêu cầu chuyển tài khoản đã hết hạn. Vui lòng đăng nhập ERP lại.", 400)
    if pending.access_expires_at <= now() and not pending.refresh_token:
        await db.delete(pending)
        await db.commit()
        raise AppError("Phiên đăng nhập ERP đã hết hạn. Vui lòng đăng nhập ERP lại.", 400)
    if not get_settings().sso_allow_email_linking:
        await db.delete(pending)
        await db.commit()
        raise AppError("Liên kết tài khoản SSO hiện không được bật.", 403)

    user = await db.scalar(select(User).where(User.id == pending.user_id).with_for_update())
    if not user or not user.is_active or user.must_change_password or (
        user.locked_until and user.locked_until > now()
    ):
        await db.delete(pending)
        await db.commit()
        raise AppError("Tài khoản này hiện không được phép đăng nhập.", 403)

    linked_identity = await db.scalar(
        select(ErpStaffIdentity).where(
            (ErpStaffIdentity.staff_id == pending.staff_id)
            | (ErpStaffIdentity.user_id == user.id)
        )
    )
    if linked_identity and (
        linked_identity.staff_id != pending.staff_id or linked_identity.user_id != user.id
    ):
        await db.delete(pending)
        await db.commit()
        raise AppError("Tài khoản ERP đã được liên kết với tài khoản ứng dụng khác.", 409)

    user.password_hash = hash_password(secrets.token_urlsafe(48))
    user.sso_only = True
    user.failed_logins = 0
    user.locked_until = None
    if not linked_identity:
        db.add(ErpStaffIdentity(user_id=user.id, staff_id=pending.staff_id))

    access_token = decrypt_sso_secret(pending.access_token)
    refresh_token = decrypt_sso_secret(pending.refresh_token) if pending.refresh_token else None
    access_expires_at = pending.access_expires_at
    user_agent = pending.user_agent
    await db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    await db.delete(pending)
    session_token = await create_session(
        db,
        user,
        user_agent,
        sso_access_token=access_token,
        sso_refresh_token=refresh_token,
        sso_access_expires_at=access_expires_at,
    )
    return user, session_token


def sso_display_name(value: object, email: str) -> str:
    """Normalize a provider's optional name claim to the member profile limit."""
    candidate = value if isinstance(value, str) else email.split("@", 1)[0]
    cleaned = re.sub(r"\s+", " ", candidate).strip()
    if len(cleaned) < 2:
        cleaned = email.split("@", 1)[0]
    return cleaned[:40]


async def create_session(
    db: AsyncSession,
    user: User,
    user_agent: str | None,
    *,
    sso_access_token: str | None = None,
    sso_refresh_token: str | None = None,
    sso_access_expires_at: datetime | None = None,
) -> str:
    """Create a server-side session and return the raw cookie token."""
    token = new_token()
    db.add(
        UserSession(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=now() + timedelta(days=get_settings().session_ttl_days),
            user_agent=(user_agent or "")[:255] or None,
            sso_access_token=encrypt_sso_secret(sso_access_token) if sso_access_token else None,
            sso_refresh_token=encrypt_sso_secret(sso_refresh_token) if sso_refresh_token else None,
            sso_access_expires_at=sso_access_expires_at,
        )
    )
    # Opportunistic cleanup of expired sessions.
    await db.execute(delete(UserSession).where(UserSession.expires_at < now()))
    await db.commit()
    return token


async def get_user_by_session(db: AsyncSession, token: str) -> User | None:
    session = await db.scalar(
        select(UserSession).where(
            UserSession.token_hash == hash_token(token),
            UserSession.expires_at > now(),
        )
    )
    if not session:
        return None
    user = await db.get(User, session.user_id)
    if not user or not user.is_active or (user.locked_until and user.locked_until > now()):
        return None
    if session.sso_access_token and not await validate_sso_session(db, session, user):
        await db.delete(session)
        await db.commit()
        return None
    return user


async def validate_sso_session(db: AsyncSession, session: UserSession, user: User) -> bool:
    """Re-check ERP staff status on every app request using an SSO session."""
    settings = get_settings()
    access_token = decrypt_sso_secret(session.sso_access_token or "")
    if session.sso_access_expires_at and session.sso_access_expires_at <= now():
        if not session.sso_refresh_token:
            return False
        refresh_token = decrypt_sso_secret(session.sso_refresh_token)
        try:
            async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
                token_response = await client.post(
                    f"{settings.erp_internal_url.rstrip('/')}/oauth/token",
                    data={
                        "grant_type": "refresh_token",
                        "client_id": settings.sso_client_id,
                        "client_secret": settings.sso_client_secret,
                        "refresh_token": refresh_token,
                    },
                    headers={"Accept": "application/json"},
                )
            if token_response.status_code in (400, 401, 403):
                return False
            token_response.raise_for_status()
            token_data = token_response.json()
        except httpx.HTTPError as error:
            raise AppError("Không thể xác minh phiên đăng nhập ERP. Vui lòng thử lại.", 503) from error
        except ValueError as error:
            raise AppError("ERP trả về dữ liệu phiên đăng nhập không hợp lệ.", 503) from error
        if (
            not isinstance(token_data, dict)
            or not isinstance(token_data.get("access_token"), str)
            or not token_data["access_token"]
        ):
            raise AppError("ERP trả về dữ liệu phiên đăng nhập không hợp lệ.", 503)
        expires_in = token_data.get("expires_in")
        if (
            not isinstance(expires_in, (int, float))
            or isinstance(expires_in, bool)
            or expires_in <= 0
        ):
            raise AppError("ERP trả về dữ liệu phiên đăng nhập không hợp lệ.", 503)
        access_token = token_data["access_token"]
        session.sso_access_token = encrypt_sso_secret(access_token)
        rotated_refresh = token_data.get("refresh_token")
        if isinstance(rotated_refresh, str) and rotated_refresh:
            session.sso_refresh_token = encrypt_sso_secret(rotated_refresh)
        session.sso_access_expires_at = now() + timedelta(seconds=expires_in)
        await db.commit()

    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            staff_response = await client.get(
                f"{settings.erp_internal_url.rstrip('/')}/api/oauth/user",
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
        if staff_response.status_code in (401, 403):
            return False
        staff_response.raise_for_status()
        staff = staff_response.json()
    except httpx.HTTPError as error:
        raise AppError("Không thể xác minh trạng thái nhân viên với ERP. Vui lòng thử lại.", 503) from error
    except ValueError as error:
        raise AppError("ERP trả về dữ liệu nhân viên không hợp lệ.", 503) from error
    if (
        not isinstance(staff, dict)
        or not isinstance(staff.get("sub"), str)
        or not isinstance(staff.get("email"), str)
        or not isinstance(staff.get("name"), str)
    ):
        raise AppError("ERP trả về dữ liệu nhân viên không hợp lệ.", 503)
    identity = await db.scalar(select(ErpStaffIdentity).where(ErpStaffIdentity.user_id == user.id))
    return bool(identity and staff["sub"] == identity.staff_id)


async def destroy_session(db: AsyncSession, token: str) -> None:
    await db.execute(delete(UserSession).where(UserSession.token_hash == hash_token(token)))
    await db.commit()


async def request_password_reset(db: AsyncSession, email: str) -> str | None:
    """Queue a reset for an existing user without changing their credentials. Returns display_name if newly queued."""
    email = normalize_email(email)
    enforce_limit(f"account-request:reset:{hash_token(email)}", 5, 900)
    user = await db.scalar(select(User).where(User.email == email, User.is_active))
    if user:
        inserted = await db.scalar(
            pg_insert(AccountRequest)
            .values(email=email, purpose="reset", display_name=user.display_name)
            .on_conflict_do_nothing(constraint="uq_account_requests_email_purpose")
            .returning(AccountRequest.id)
        )
        await db.commit()
        if inserted is not None:
            return user.display_name
    return None


async def change_password(db: AsyncSession, user: User, new_password: str) -> None:
    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    user.failed_logins = 0
    user.locked_until = None
    await db.commit()
