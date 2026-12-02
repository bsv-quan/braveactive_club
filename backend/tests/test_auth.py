from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select

from app.api.routes import auth as auth_routes
from app.core.errors import AppError
from app.core.security import encrypt_sso_secret, hash_password, hash_token
from app.db.session import SessionFactory
from app.models import AccountRequest, ErpStaffIdentity, PendingSsoMigration, SsoAuthorization, User, UserSession
from app.services import auth as auth_service
from app.services.auth import get_or_create_sso_user
from tests.conftest import register


async def admin_login(client):
    async with SessionFactory() as db:
        db.add(User(email="admin@bravesoft.com.vn", display_name="Admin", role="admin",
                    password_hash=hash_password("TestPass123")))
        await db.commit()
    result = await client.post("/api/auth/login", json={"email": "admin@bravesoft.com.vn", "password": "TestPass123"})
    assert result.status_code == 200
    return {"X-CSRF-Token": result.json()["csrfToken"]}


async def test_register_approval_first_login_and_reset(client):
    email = "new@bravesoft.com.vn"
    response = await client.post("/api/auth/register", json={"email": email, "displayName": "New User"})
    assert response.status_code == 404
    assert (await client.post("/api/auth/login", json={"email": email, "password": "TestPass123"})).status_code == 401
    admin = await admin_login(client)
    created = await client.post("/api/admin/users", json={
        "email": email, "displayName": "New User", "password": "TempPass123",
    }, headers=admin)
    assert created.status_code == 201
    login = await client.post("/api/auth/login", json={"email": email, "password": "TempPass123"})
    assert login.status_code == 200 and login.json()["user"]["mustChangePassword"]
    csrf = {"X-CSRF-Token": login.json()["csrfToken"]}
    assert (await client.post("/api/posts", data={"content": "blocked"}, headers=csrf)).status_code == 403
    assert (await client.post("/api/auth/change-password", json={"password": "NewPass123"}, headers=csrf)).status_code == 200
    unknown = await client.post("/api/auth/forgot-password", json={"email": "missing@bravesoft.com.vn"})
    known = await client.post("/api/auth/forgot-password", json={"email": email})
    assert unknown.json() == known.json()
    assert (await client.get("/api/auth/me")).json()["user"] is not None
    admin_login_response = await client.post("/api/auth/login", json={"email": "admin@bravesoft.com.vn", "password": "TestPass123"})
    admin = {"X-CSRF-Token": admin_login_response.json()["csrfToken"]}
    requests = (await client.get("/api/admin/requests")).json()["requests"]
    assert len(requests) == 1 and requests[0]["purpose"] == "reset"
    assert (await client.post(f"/api/admin/requests/{requests[0]['id']}/approve", json={"password": "SecondPass123"}, headers=admin)).status_code == 200
    assert (await client.post("/api/auth/login", json={"email": email, "password": "NewPass123"})).status_code == 401
    login = await client.post("/api/auth/login", json={"email": email, "password": "SecondPass123"})
    assert login.status_code == 200 and login.json()["user"]["mustChangePassword"]


async def test_admin_permissions_and_last_admin_protection(client):
    assert (await client.get("/api/admin/users")).status_code == 401
    member = await register(client)
    assert (await client.get("/api/admin/users")).status_code == 403
    assert (await client.post("/api/admin/users", json={"email": "bad@bravesoft.com.vn", "displayName": "Bad", "password": "TestPass123"}, headers=member)).status_code == 403
    admin = await admin_login(client)
    users = (await client.get("/api/admin/users")).json()["users"]
    own_id = next(u["id"] for u in users if u["role"] == "admin")
    assert (await client.delete(f"/api/admin/users/{own_id}", headers=admin)).status_code == 400
    assert (await client.patch(f"/api/admin/users/{own_id}", json={"displayName": "Admin", "role": "user"}, headers=admin)).status_code == 400


async def test_company_domain_and_deduplicated_requests(client):
    assert (await client.post("/api/auth/check-email", json={"email": "person@example.com"})).json() == {"allowed": False}
    for domain in ("bravesoft.vn", "bravesoft.com.vn"):
        response = await client.post(
            "/api/auth/check-email",
            json={"email": f"person@{domain}"},
            headers={"Origin": "http://localhost:3000"},
        )
        assert response.status_code == 200
        assert response.json() == {"allowed": True}
    assert (await client.post(
        "/api/auth/check-email",
        json={"email": "person@bravesoft.com.vn"},
        headers={"Origin": "https://evil.example"},
    )).status_code == 403
    assert (await client.post("/api/auth/register", json={"email": "person@example.com", "displayName": "User"})).status_code == 404
    body = {"email": "a@bravesoft.com.vn", "displayName": "Alice"}
    assert (await client.post("/api/auth/register", json=body)).status_code == 404
    assert (await client.post("/api/auth/register", json=body)).status_code == 404
    new_domain_body = {"email": "b@bravesoft.vn", "displayName": "Bob"}
    assert (await client.post("/api/auth/register", json=new_domain_body)).status_code == 404
    assert (await client.post("/api/auth/register", json=new_domain_body)).status_code == 404
    async with SessionFactory() as db:
        assert len((await db.scalars(select(AccountRequest))).all()) == 0


async def test_sso_is_disabled_without_provider_configuration(client):
    status = await client.get("/api/auth/sso/status")
    assert status.status_code == 200
    assert status.json() == {"enabled": False}
    response = await client.get("/api/auth/sso/login")
    assert response.status_code == 303
    assert "sso_error=config_missing" in response.headers["location"]


async def test_sso_links_by_staff_id_and_creates_regular_member(monkeypatch):
    settings = sso_settings()
    settings.sso_allow_email_linking = False
    monkeypatch.setattr(auth_service, "get_settings", lambda: settings)
    async with SessionFactory() as db:
        first = await get_or_create_sso_user(db, "staff-001", "New.Member@bravesoft.vn", "New Member")
        second = await get_or_create_sso_user(db, "staff-001", "new.member@bravesoft.vn", "Other Name")
        assert first.id == second.id
        identity = await db.scalar(select(ErpStaffIdentity).where(ErpStaffIdentity.user_id == first.id))
        assert identity.staff_id == "staff-001"
        assert first.email == "new.member@bravesoft.vn"
        assert first.role == "user"
        assert first.is_active is True
        assert first.must_change_password is False
        assert first.sso_only is True


async def test_sso_email_migration_requires_confirmation_and_rejects_locked_accounts(monkeypatch):
    async with SessionFactory() as db:
        settings = sso_settings()
        settings.sso_allow_email_linking = False
        monkeypatch.setattr(auth_service, "get_settings", lambda: settings)
        existing = User(
            email="existing@bravesoft.vn",
            display_name="Existing",
            role="admin",
            password_hash=hash_password("TestPass123"),
        )
        db.add(existing)
        await db.commit()
        with pytest.raises(AppError):
            await get_or_create_sso_user(db, "staff-010", existing.email, "Existing")

        settings.sso_allow_email_linking = True
        with pytest.raises(AppError) as migration_required:
            await get_or_create_sso_user(db, "staff-010", existing.email, "Existing")
        assert migration_required.value.status_code == 409
        assert existing.sso_only is False

        db.add(
            PendingSsoMigration(
                flow_cookie_hash=hash_token("migration-flow"),
                user_id=existing.id,
                staff_id="staff-010",
                access_token=encrypt_sso_secret("migration-access"),
                refresh_token=encrypt_sso_secret("migration-refresh"),
                access_expires_at=auth_service.now() + timedelta(hours=1),
                next_path="/",
                expires_at=auth_service.now() + timedelta(minutes=10),
            )
        )
        await db.commit()
        linked, _ = await auth_service.complete_sso_migration(db, hash_token("migration-flow"))
        identity = await db.scalar(select(ErpStaffIdentity).where(ErpStaffIdentity.staff_id == "staff-010"))
        assert linked.role == "admin"
        assert identity.user_id == existing.id
        assert linked.sso_only is True
        with pytest.raises(AppError) as error:
            await auth_service.authenticate(db, existing.email, "TestPass123")
        assert error.value.status_code == 401

        linked.locked_until = auth_service.now() + timedelta(minutes=5)
        await db.commit()
        with pytest.raises(AppError):
            await get_or_create_sso_user(db, "staff-010", existing.email, "Existing")
        linked.locked_until = None
        linked.is_active = False
        await db.commit()
        with pytest.raises(AppError):
            await get_or_create_sso_user(db, "staff-010", existing.email, "Existing")


async def test_sso_denies_accounts_waiting_for_approval():
    async with SessionFactory() as db:
        db.add(AccountRequest(email="pending@bravesoft.vn", purpose="register", display_name="Pending"))
        await db.commit()
        with pytest.raises(AppError):
            await get_or_create_sso_user(db, "staff-011", "pending@bravesoft.vn", "Pending")


async def test_sso_migration_revokes_existing_sessions():
    async with SessionFactory() as db:
        existing = User(
            email="migration@bravesoft.vn",
            display_name="Migration User",
            password_hash=hash_password("TestPass123"),
        )
        db.add(existing)
        await db.commit()
        old_token = await auth_service.create_session(db, existing, "test-agent")
        old_session_hash = hash_token(old_token)
        assert await db.scalar(select(UserSession.id).where(UserSession.user_id == existing.id)) is not None
        db.add(
            PendingSsoMigration(
                flow_cookie_hash=hash_token("session-migration-flow"),
                user_id=existing.id,
                staff_id="staff-migration",
                access_token=encrypt_sso_secret("session-migration-access"),
                refresh_token=None,
                access_expires_at=auth_service.now() + timedelta(hours=1),
                next_path="/",
                expires_at=auth_service.now() + timedelta(minutes=10),
            )
        )
        await db.commit()

        await auth_service.complete_sso_migration(db, hash_token("session-migration-flow"))

        assert existing.sso_only is True
        assert await db.scalar(
            select(UserSession.id).where(
                UserSession.user_id == existing.id,
                UserSession.token_hash == old_session_hash,
            )
        ) is None
        assert await db.scalar(select(UserSession.id).where(UserSession.user_id == existing.id)) is not None


def test_sso_next_path_is_allowlisted():
    assert auth_routes._safe_next_path("/activities/123") == "/activities/123"
    assert auth_routes._safe_next_path("/community/posts/123") == "/community/posts/123"
    assert auth_routes._safe_next_path("https://evil.example") == "/"
    assert auth_routes._safe_next_path("//evil.example") == "/"
    assert auth_routes._safe_next_path("/activities/../admin") == "/"
    assert auth_routes._safe_next_path("/register") == "/"


def sso_settings():
    return SimpleNamespace(
        sso_enabled=True,
        sso_client_id="test-client",
        sso_client_secret="test-secret",
        sso_redirect_uri="https://braveactive.example/sso/callback",
        erp_public_url="https://is.example",
        erp_internal_url="https://is.example",
        frontend_base_url="https://braveactive.example",
        app_public_url="https://braveactive.example/",
        sso_allow_email_linking=False,
        secret_key="dev-only-insecure-secret-change-me",
        session_ttl_days=7,
        cookie_secure=False,
    )


async def test_sso_login_runs_client_check_and_redirects_with_pkce(client, monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"ready": True, "sso_check": "ready-ticket"}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            assert url == "https://is.example/oauth/client-check"
            assert kwargs["data"] == {
                "client_id": "test-client",
                "client_secret": "test-secret",
                "redirect_uri": "https://braveactive.example/sso/callback",
            }
            assert kwargs["headers"]["Accept"] == "application/json"
            return FakeResponse()

    monkeypatch.setattr(auth_routes, "get_settings", sso_settings)
    monkeypatch.setattr(auth_service, "get_settings", sso_settings)
    monkeypatch.setattr(auth_routes.httpx, "AsyncClient", lambda **kwargs: FakeClient())

    response = await client.get("/api/auth/sso/login?next=%2Factivities&force=1")
    assert response.status_code == 302
    parsed = urlparse(response.headers["location"])
    params = parse_qs(parsed.query, keep_blank_values=True)
    assert parsed.path == "/oauth/authorize"
    assert params["response_type"] == ["code"]
    assert params["redirect_uri"] == ["https://braveactive.example/sso/callback"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["sso_check"] == ["ready-ticket"]
    assert params["scope"] == [""]
    assert params["app_return"] == ["https://braveactive.example/"]
    assert params["prompt"] == ["login"]
    assert "client_secret" not in parsed.query
    assert response.headers["Cache-Control"] == "no-store"
    cookie = response.headers["set-cookie"]
    assert "ba_sso_flow=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert "Max-Age=600" in cookie
    async with SessionFactory() as db:
        auth = await db.scalar(select(SsoAuthorization))
        assert auth.next_path == "/activities"
        assert auth.code_verifier
        assert auth.state_hash == hash_token(params["state"][0])
        assert auth.flow_cookie_hash

    secure_settings = sso_settings()
    secure_settings.cookie_secure = True
    monkeypatch.setattr(auth_routes, "get_settings", lambda: secure_settings)
    secure_response = await client.get(
        "/api/auth/sso/login?next=%2Fcommunity",
        cookies={auth_routes.SSO_FORCE_LOGIN_COOKIE: "1"},
    )
    assert "Secure" in secure_response.headers["set-cookie"]
    secure_params = parse_qs(urlparse(secure_response.headers["location"]).query)
    assert secure_params["prompt"] == ["login"]


async def test_sso_login_shows_safe_error_when_erp_denies_client(client, monkeypatch):
    class DeniedResponse:
        def raise_for_status(self):
            raise auth_routes.httpx.HTTPStatusError(
                "denied",
                request=auth_routes.httpx.Request("POST", "https://is.example/oauth/client-check"),
                response=auth_routes.httpx.Response(403),
            )

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            return DeniedResponse()

    monkeypatch.setattr(auth_routes, "get_settings", sso_settings)
    monkeypatch.setattr(auth_routes.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    response = await client.get("/api/auth/sso/login")
    assert response.status_code == 303
    assert "sso_error=client_denied" in response.headers["location"]
    assert response.headers["Cache-Control"] == "no-store"
    assert "test-secret" not in response.headers["location"]


async def test_sso_callback_exchanges_code_and_creates_session(client, monkeypatch):
    state = "test-state"
    verifier = "test-code-verifier"
    flow_cookie = "test-flow-cookie"
    async with SessionFactory() as db:
        db.add(
            SsoAuthorization(
                state_hash=hash_token(state),
                flow_cookie_hash=hash_token(flow_cookie),
                code_verifier=encrypt_sso_secret(verifier),
                next_path="/activities",
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
        )
        await db.commit()

    class FakeResponse:
        def __init__(self, payload, status_code=200):
            self.payload = payload
            self.status_code = status_code

        def raise_for_status(self):
            if self.status_code >= 400:
                raise auth_routes.httpx.HTTPStatusError(
                    "error",
                    request=auth_routes.httpx.Request("GET", "https://is.example"),
                    response=auth_routes.httpx.Response(self.status_code),
                )

        def json(self):
            return self.payload

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            assert url == "https://is.example/oauth/token"
            assert kwargs["data"] == {
                "grant_type": "authorization_code",
                "client_id": "test-client",
                "client_secret": "test-secret",
                "redirect_uri": "https://braveactive.example/sso/callback",
                "code": "auth-code",
                "code_verifier": verifier,
            }
            return FakeResponse(
                {"access_token": "access-secret", "refresh_token": "refresh-secret", "expires_in": 3600}
            )

        async def get(self, url, **kwargs):
            assert url == "https://is.example/api/oauth/user"
            assert kwargs["headers"]["Authorization"] == "Bearer access-secret"
            return FakeResponse(
                {
                    "sub": "staff-002",
                    "name": "SSO Member",
                    "email": "sso.member@bravesoft.vn",
                    "division_code": "DEV",
                    "admin_flg": True,
                }
            )

    monkeypatch.setattr(auth_routes, "get_settings", sso_settings)
    monkeypatch.setattr(auth_service, "get_settings", sso_settings)
    monkeypatch.setattr(auth_routes.httpx, "AsyncClient", lambda **kwargs: FakeClient())

    response = await client.get(
        f"/api/auth/sso/callback?state={state}&code=auth-code",
        cookies={auth_routes.SSO_FLOW_COOKIE: flow_cookie},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/activities"
    assert response.headers["Cache-Control"] == "no-store"
    assert "ba_sso_flow=" in response.headers["set-cookie"]
    session = await client.get("/api/auth/me")
    assert session.json()["user"]["email"] == "sso.member@bravesoft.vn"
    assert session.json()["user"]["role"] == "user"
    async with SessionFactory() as db:
        identity = await db.scalar(select(ErpStaffIdentity).where(ErpStaffIdentity.staff_id == "staff-002"))
        user = await db.get(User, identity.user_id)
        user_session = await db.scalar(select(UserSession).where(UserSession.user_id == user.id))
        assert user_session.sso_access_token != "access-secret"
        assert user_session.sso_refresh_token != "refresh-secret"


async def test_sso_matching_account_waits_for_confirmation_before_migration(client, monkeypatch):
    settings = sso_settings()
    settings.sso_allow_email_linking = True
    monkeypatch.setattr(auth_routes, "get_settings", lambda: settings)
    monkeypatch.setattr(auth_service, "get_settings", lambda: settings)
    async with SessionFactory() as db:
        existing = User(
            email="existing.sso@bravesoft.vn",
            display_name="Existing SSO",
            role="user",
            password_hash=hash_password("ExistingPass123"),
        )
        db.add(existing)
        await db.commit()
        original_password_hash = existing.password_hash

    state, flow_cookie = "migration-state", "migration-flow-cookie"
    async with SessionFactory() as db:
        db.add(
            SsoAuthorization(
                state_hash=hash_token(state),
                flow_cookie_hash=hash_token(flow_cookie),
                code_verifier=encrypt_sso_secret("migration-verifier"),
                next_path="/activities",
                expires_at=auth_service.now() + timedelta(minutes=10),
            )
        )
        await db.commit()

    class FakeResponse:
        def __init__(self, payload, status_code=200):
            self.payload = payload
            self.status_code = status_code

        def raise_for_status(self):
            if self.status_code >= 400:
                raise auth_routes.httpx.HTTPStatusError(
                    "error",
                    request=auth_routes.httpx.Request("GET", "https://is.example"),
                    response=auth_routes.httpx.Response(self.status_code),
                )

        def json(self):
            return self.payload

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            return FakeResponse(
                {"access_token": "pending-access", "refresh_token": "pending-refresh", "expires_in": 3600}
            )

        async def get(self, url, **kwargs):
            return FakeResponse(
                {"sub": "staff-existing", "name": "Existing SSO", "email": "existing.sso@bravesoft.vn"}
            )

    monkeypatch.setattr(auth_routes.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    callback = await client.get(
        f"/api/auth/sso/callback?state={state}&code=migration-code",
        cookies={auth_routes.SSO_FLOW_COOKIE: flow_cookie},
    )
    assert callback.status_code == 303
    assert callback.headers["location"] == "/login?sso_migration=required&next=%2Factivities"
    assert "ba_sso_migration=" in callback.headers["set-cookie"]
    assert (await client.get("/api/auth/me")).json()["user"] is None

    async with SessionFactory() as db:
        existing = await db.scalar(select(User).where(User.email == "existing.sso@bravesoft.vn"))
        assert existing.password_hash == original_password_hash
        assert existing.sso_only is False
        assert await db.scalar(select(ErpStaffIdentity.id)) is None
        assert await db.scalar(select(PendingSsoMigration.id)) is not None

    migrated = await client.post("/api/auth/sso/migration/confirm")
    assert migrated.status_code == 200
    assert migrated.json()["user"]["email"] == "existing.sso@bravesoft.vn"
    assert "ba_session=" in migrated.headers["set-cookie"]
    assert "ba_sso_migration=" in migrated.headers["set-cookie"]
    current = await client.get("/api/auth/me")
    assert current.json()["user"]["email"] == "existing.sso@bravesoft.vn"
    async with SessionFactory() as db:
        existing = await db.scalar(select(User).where(User.email == "existing.sso@bravesoft.vn"))
        assert existing.sso_only is True
        assert existing.password_hash != original_password_hash
        assert await db.scalar(select(ErpStaffIdentity.staff_id)) == "staff-existing"
        assert await db.scalar(select(PendingSsoMigration.id)) is None


async def test_sso_migration_can_be_cancelled_without_changing_account(client):
    async with SessionFactory() as db:
        existing = User(
            email="cancel.migration@bravesoft.vn",
            display_name="Cancel Migration",
            password_hash=hash_password("KeepPass123"),
        )
        db.add(existing)
        await db.flush()
        db.add(
            PendingSsoMigration(
                flow_cookie_hash=hash_token("cancel-migration-cookie"),
                user_id=existing.id,
                staff_id="staff-cancel",
                access_token=encrypt_sso_secret("cancel-access"),
                refresh_token=None,
                access_expires_at=auth_service.now() + timedelta(hours=1),
                next_path="/",
                expires_at=auth_service.now() + timedelta(minutes=10),
            )
        )
        original_password_hash = existing.password_hash
        await db.commit()

    response = await client.post(
        "/api/auth/sso/migration/cancel",
        cookies={auth_routes.SSO_MIGRATION_COOKIE: "cancel-migration-cookie"},
    )
    assert response.status_code == 200
    async with SessionFactory() as db:
        existing = await db.scalar(select(User).where(User.email == "cancel.migration@bravesoft.vn"))
        assert existing.password_hash == original_password_hash
        assert existing.sso_only is False
        assert await db.scalar(select(ErpStaffIdentity.id)) is None
        assert await db.scalar(select(PendingSsoMigration.id)) is None


async def test_sso_callback_rejects_replayed_or_expired_state(client, monkeypatch):
    monkeypatch.setattr(auth_routes, "get_settings", sso_settings)
    monkeypatch.setattr(
        auth_routes.httpx,
        "AsyncClient",
        lambda **kwargs: pytest.fail("A callback without a valid state must not call ERP."),
    )
    state = "expired-state"
    flow_cookie = "expired-flow"
    async with SessionFactory() as db:
        db.add(SsoAuthorization(
            state_hash=hash_token(state),
            flow_cookie_hash=hash_token(flow_cookie),
            code_verifier=encrypt_sso_secret("expired-verifier"),
            next_path="/community",
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        ))
        await db.commit()
    response = await client.get(
        f"/api/auth/sso/callback?state={state}&code=auth-code",
        cookies={auth_routes.SSO_FLOW_COOKIE: flow_cookie},
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login?sso_error=failed")
    async with SessionFactory() as db:
        assert await db.scalar(select(SsoAuthorization.id)) is None
    replay = await client.get(
        f"/api/auth/sso/callback?state={state}&code=auth-code",
        cookies={auth_routes.SSO_FLOW_COOKIE: flow_cookie},
    )
    assert replay.status_code == 303
    assert (await client.get("/api/auth/me")).json()["user"] is None


async def test_sso_callback_consumes_state_when_state_does_not_match(client, monkeypatch):
    monkeypatch.setattr(auth_routes, "get_settings", sso_settings)
    monkeypatch.setattr(
        auth_routes.httpx,
        "AsyncClient",
        lambda **kwargs: pytest.fail("A callback with a mismatched state must not call ERP."),
    )
    flow_cookie = "mismatched-flow"
    async with SessionFactory() as db:
        db.add(SsoAuthorization(
            state_hash=hash_token("expected-state"),
            flow_cookie_hash=hash_token(flow_cookie),
            code_verifier=encrypt_sso_secret("expected-verifier"),
            next_path="/community",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        ))
        await db.commit()
    response = await client.get(
        "/api/auth/sso/callback?state=wrong-state&code=auth-code",
        cookies={auth_routes.SSO_FLOW_COOKIE: flow_cookie},
    )
    assert response.status_code == 303
    async with SessionFactory() as db:
        assert await db.scalar(select(SsoAuthorization.id)) is None


async def test_sso_callback_handles_token_exchange_failure(client, monkeypatch):
    state, flow_cookie = "token-failure-state", "token-failure-flow"
    async with SessionFactory() as db:
        db.add(SsoAuthorization(
            state_hash=hash_token(state),
            flow_cookie_hash=hash_token(flow_cookie),
            code_verifier=encrypt_sso_secret("valid-verifier"),
            next_path="/community",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        ))
        await db.commit()

    class FailedTokenResponse:
        def raise_for_status(self):
            raise auth_routes.httpx.HTTPStatusError(
                "token failure",
                request=auth_routes.httpx.Request("POST", "https://is.example/oauth/token"),
                response=auth_routes.httpx.Response(400),
            )

        def json(self):
            return {}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            return FailedTokenResponse()

    monkeypatch.setattr(auth_routes, "get_settings", sso_settings)
    monkeypatch.setattr(auth_routes.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    response = await client.get(
        f"/api/auth/sso/callback?state={state}&code=auth-code",
        cookies={auth_routes.SSO_FLOW_COOKIE: flow_cookie},
    )
    assert response.status_code == 303
    assert "sso_error=failed" in response.headers["location"]


async def test_sso_callback_rejects_inactive_erp_profile(client, monkeypatch):
    state, flow_cookie = "inactive-state", "inactive-flow"
    async with SessionFactory() as db:
        db.add(SsoAuthorization(
            state_hash=hash_token(state),
            flow_cookie_hash=hash_token(flow_cookie),
            code_verifier=encrypt_sso_secret("valid-verifier"),
            next_path="/community",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        ))
        await db.commit()

    class TokenResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"access_token": "secret", "expires_in": 3600}

    class InactiveProfileResponse:
        status_code = 403

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            return TokenResponse()

        async def get(self, url, **kwargs):
            return InactiveProfileResponse()

    monkeypatch.setattr(auth_routes, "get_settings", sso_settings)
    monkeypatch.setattr(auth_routes.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    response = await client.get(
        f"/api/auth/sso/callback?state={state}&code=auth-code",
        cookies={auth_routes.SSO_FLOW_COOKIE: flow_cookie},
    )
    assert response.status_code == 303
    assert "sso_error=staff_inactive" in response.headers["location"]


async def test_erp_revocation_invalidates_the_local_app_session(client, monkeypatch):
    await register(client)
    async with SessionFactory() as db:
        user = await db.scalar(select(User))
        db.add(ErpStaffIdentity(user_id=user.id, staff_id="staff-003"))
        session = await db.scalar(select(UserSession))
        session.sso_access_token = encrypt_sso_secret("revoked-access-token")
        session.sso_access_expires_at = datetime.now(timezone.utc) + timedelta(minutes=30)
        await db.commit()

    class RevokedStaffResponse:
        status_code = 403

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, **kwargs):
            assert url == "https://is.example/api/oauth/user"
            return RevokedStaffResponse()

    monkeypatch.setattr(auth_service, "get_settings", sso_settings)
    monkeypatch.setattr(auth_service.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    response = await client.get("/api/auth/me")
    assert response.status_code == 200
    assert response.json()["user"] is None
    async with SessionFactory() as db:
        assert await db.scalar(select(UserSession.id)) is None


async def test_sso_logout_revokes_token_and_redirects_to_erp(client, monkeypatch):
    csrf = await register(client)
    assert (await client.get("/api/auth/me")).json()["user"] is not None
    async with SessionFactory() as db:
        session = await db.scalar(select(UserSession))
        user = await db.scalar(select(User))
        db.add(ErpStaffIdentity(user_id=user.id, staff_id="staff-001"))
        session.sso_access_token = encrypt_sso_secret("access-secret")
        session.sso_refresh_token = encrypt_sso_secret("refresh-secret")
        session.sso_access_expires_at = datetime.now(timezone.utc) + timedelta(minutes=30)
        await db.commit()
        assert session.sso_access_token

    class FakeResponse:
        status_code = 204

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            assert url == "https://is.example/oauth/logout"
            assert kwargs["headers"]["Authorization"] == "Bearer access-secret"
            return FakeResponse()

        async def get(self, url, **kwargs):
            assert url == "https://is.example/api/oauth/user"
            return type("StaffResponse", (), {
                "status_code": 200,
                "raise_for_status": lambda self: None,
                "json": lambda self: {
                    "sub": "staff-001",
                    "name": "Alice",
                    "email": "a@bravesoft.com.vn",
                },
            })()

    monkeypatch.setattr(auth_routes, "get_settings", sso_settings)
    monkeypatch.setattr(auth_service, "get_settings", sso_settings)
    monkeypatch.setattr(auth_routes.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    response = await client.post(
        "/api/auth/logout",
        headers=csrf,
    )
    assert response.status_code == 200
    result = response.json()
    assert result["redirectUrl"].startswith("https://is.example/oauth/sso-logout?")
    assert "app_return=https%3A%2F%2Fbraveactive.example%2Fcommunity" in result["redirectUrl"]
    assert "ba_sso_force_login=1" in response.headers["set-cookie"]


async def test_guest_session_csrf_and_origin(client):
    assert (await client.get("/api/auth/me")).json() == {"user": None, "csrfToken": None}
    csrf = await register(client)
    assert (await client.post("/api/posts", data={"content": "hello"})).status_code == 403
    assert (await client.post("/api/posts", data={"content": "hello"}, headers=csrf)).status_code == 201
    assert (await client.post("/api/auth/login", json={"email": "a@bravesoft.com.vn", "password": "x"},
                              headers={"Origin": "https://evil.example"})).status_code == 403
    assert (await client.post("/api/auth/logout", headers=csrf)).status_code == 200
    assert (await client.get("/api/auth/me")).json()["user"] is None


async def test_hidden_posts_are_admin_only(client):
    csrf = await register(client)
    post = await client.post("/api/posts", data={"content": "Visible post"}, headers=csrf)
    post_id = post.json()["id"]
    admin = await admin_login(client)
    assert (await client.patch(f"/api/admin/posts/{post_id}/visibility", json={"hidden": True}, headers=admin)).status_code == 200
    assert (await client.get("/api/posts")).json()["posts"] == []
    assert (await client.get(f"/api/posts/{post_id}")).status_code == 404
    assert (await client.get(f"/api/posts/{post_id}/comments")).status_code == 404
    assert (await client.get("/api/admin/posts")).json()["posts"][0]["hidden"] is True
    assert (await client.patch(f"/api/admin/posts/{post_id}/visibility", json={"hidden": False}, headers=admin)).status_code == 200
    assert (await client.get("/api/posts")).json()["posts"] == []
    assert (await client.get("/api/admin/posts")).json()["posts"][0]["approved"] is False


async def test_login_lockout_and_rate_limit(client):
    await register(client)
    for _ in range(5):
        response = await client.post("/api/auth/login", json={"email": "a@bravesoft.com.vn", "password": "wrong-pass1"})
        assert response.status_code == 401
    locked = await client.post("/api/auth/login", json={"email": "a@bravesoft.com.vn", "password": "TestPass123"})
    assert locked.status_code == 429


async def test_admin_can_create_update_and_delete_user(client):
    csrf = await admin_login(client)
    created = await client.post("/api/admin/users", json={
        "email": "member@bravesoft.com.vn",
        "role": "user", "password": "TempPass123",
    }, headers=csrf)
    assert created.status_code == 201
    user_id = created.json()["id"]
    created_user = next(user for user in (await client.get("/api/admin/users")).json()["users"]
                        if user["id"] == user_id)
    assert created_user["displayName"] == "member"
    updated = await client.patch(f"/api/admin/users/{user_id}", json={
        "displayName": "New Name", "role": "admin",
    }, headers=csrf)
    assert updated.status_code == 200
    assert any(user["id"] == user_id and user["role"] == "admin"
               for user in (await client.get("/api/admin/users")).json()["users"])
    assert (await client.delete(f"/api/admin/users/{user_id}", headers=csrf)).status_code == 200
    assert (await client.post("/api/auth/login", json={
        "email": "member@bravesoft.com.vn", "password": "TempPass123"
    })).status_code == 401
