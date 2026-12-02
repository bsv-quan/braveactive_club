"use client";

import {
  Activity,
  ArrowLeft,
  ArrowRight,
  CalendarDays,
  Gamepad2,
  KeyRound,
  Lock,
  Mail,
  Newspaper,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { useAuth } from "@/components/auth/auth-provider";
import { Button } from "@/components/ui/button";
import { Alert, PasswordField, TextField } from "@/components/ui/form-controls";
import { errorMessage } from "@/lib/api/client";
import { authApi } from "@/lib/api/auth";
import { useI18n } from "@/i18n/i18n-provider";
import { useDialog } from "@/components/ui/confirm-dialog";

export function LoginForm({
  nextPath,
  ssoError,
  ssoMigrationRequired = false,
}: {
  nextPath: string;
  ssoError?: string;
  ssoMigrationRequired?: boolean;
}) {
  const { t } = useI18n();
  const { confirm } = useDialog();
  const { login, completeSsoMigration } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [emailChecked, setEmailChecked] = useState(false);
  const [error, setError] = useState("");
  const [ssoEnabled, setSsoEnabled] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const migrationPromptStarted = useRef(false);

  useEffect(() => {
    if (ssoError) {
      let message = t("auth.login.ssoError");
      if (ssoError === "client_denied") message = t("auth.login.ssoClientDenied");
      else if (ssoError === "config_missing") message = t("auth.login.ssoConfigMissing");
      else if (ssoError === "staff_inactive") message = t("auth.login.ssoStaffInactive");
      else if (ssoError === "account_unavailable") message = t("auth.login.ssoAccountUnavailable");
      else if (ssoError === "cancelled") message = t("auth.login.ssoCancelled");
      setError(message);
    }
    authApi.ssoStatus().then(({ enabled }) => setSsoEnabled(enabled)).catch(() => setSsoEnabled(false));
  }, [ssoError, t]);

  useEffect(() => {
    if (!ssoMigrationRequired || migrationPromptStarted.current) return;
    migrationPromptStarted.current = true;
    void (async () => {
      const accepted = await confirm({
        title: t("auth.login.ssoMigrationTitle"),
        message: t("auth.login.ssoMigrationWarning"),
        confirmLabel: t("auth.login.ssoMigrationConfirm"),
      });
      if (!accepted) {
        try {
          await authApi.cancelSsoMigration();
        } catch (err) {
          setError(errorMessage(err, t("common.genericError")));
        }
        router.replace(`/login?next=${encodeURIComponent(nextPath)}`);
        return;
      }

      setSubmitting(true);
      setError("");
      try {
        await completeSsoMigration();
        router.replace(nextPath);
      } catch (err) {
        setError(errorMessage(err, t("auth.login.ssoMigrationFailed")));
        router.replace(`/login?next=${encodeURIComponent(nextPath)}`);
      } finally {
        setSubmitting(false);
      }
    })();
  }, [completeSsoMigration, confirm, nextPath, router, ssoMigrationRequired, t]);

  async function checkEmail(event: React.FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError("");
    try {
      const result = await authApi.checkEmail(email);
      if (!result.allowed) {
        setError(t("auth.login.invalidEmail"));
        return;
      }
      setEmailChecked(true);
    } catch (err) {
      setError(errorMessage(err, t("common.genericError")));
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError("");
    try {
      const sessionUser = await login(email, password);
      router.replace(
        sessionUser?.mustChangePassword
          ? `/change-password?next=${encodeURIComponent(nextPath)}`
          : nextPath,
      );
    } catch (err) {
      setError(errorMessage(err, t("common.genericError")));
      setSubmitting(false);
    }
  }

  async function beginSsoLogin() {
    window.location.assign(`/sso/login?next=${encodeURIComponent(nextPath)}`);
  }

  return (
    <section className="login-stage" aria-labelledby="login-heading">
      <div className="login-hero-panel">
        <div className="login-hero-backdrop" aria-hidden="true" />
        <div className="login-hero-content">
          <div className="login-hero-badge">
            <Activity size={15} strokeWidth={2.25} aria-hidden="true" />
            <span>{t("auth.login.heroKicker")}</span>
          </div>
          <h2 className="login-hero-title">{t("auth.login.heroTitle")}</h2>
          <p className="login-hero-desc">{t("auth.login.heroDescription")}</p>
          <ul className="login-hero-features">
            <li>
              <span className="login-hero-feature-icon" aria-hidden="true">
                <Newspaper size={16} strokeWidth={2} />
              </span>
              <span>{t("auth.login.featureCommunity")}</span>
            </li>
            <li>
              <span className="login-hero-feature-icon" aria-hidden="true">
                <CalendarDays size={16} strokeWidth={2} />
              </span>
              <span>{t("auth.login.featureActivities")}</span>
            </li>
            <li>
              <span className="login-hero-feature-icon" aria-hidden="true">
                <Gamepad2 size={16} strokeWidth={2} />
              </span>
              <span>{t("auth.login.featureGames")}</span>
            </li>
          </ul>
        </div>
      </div>

      <div className="login-form-panel">
        <header className="login-form-header">
          <h1 id="login-heading">{t("auth.login.title")}</h1>
          <p className="auth-subtitle">{t("auth.login.subtitle")}</p>
        </header>

        <form className="auth-form" onSubmit={emailChecked ? handleSubmit : checkEmail}>
          {error ? <Alert tone="error">{error}</Alert> : null}

          {emailChecked ? (
            <div className="login-email-chip">
              <div className="login-email-chip-main">
                <Mail size={15} strokeWidth={2} aria-hidden="true" />
                <span>{email}</span>
              </div>
              <button
                type="button"
                className="login-email-change"
                onClick={() => {
                  setEmailChecked(false);
                  setPassword("");
                  setError("");
                }}
              >
                <ArrowLeft size={13} strokeWidth={2.2} aria-hidden="true" />
                <span>{t("auth.login.changeEmail")}</span>
              </button>
            </div>
          ) : (
            <TextField
              label={t("auth.login.email")}
              name="email"
              type="email"
              icon={Mail}
              autoComplete="email"
              required
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                setEmailChecked(false);
                setPassword("");
              }}
            />
          )}

          {emailChecked ? (
            <>
              <PasswordField
                label={t("auth.login.password")}
                name="password"
                icon={Lock}
                autoComplete="current-password"
                required
                autoFocus
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              <div className="auth-step-actions">
                <Link className="auth-link" href="/forgot-password">
                  {t("auth.login.forgot")}
                </Link>
              </div>
              <Button type="submit" loading={submitting}>
                {t("auth.login.submit")}
              </Button>
            </>
          ) : (
            <Button type="submit" icon={ArrowRight} loading={submitting}>
              {submitting ? t("auth.login.checkingEmail") : t("auth.login.checkEmail")}
            </Button>
          )}
        </form>

        {ssoEnabled ? (
          <div className="auth-sso-area">
            <div className="auth-sso-divider" role="separator">
              <span>{t("auth.login.or")}</span>
            </div>
            <button
              type="button"
              className="auth-sso-button"
              onClick={() => void beginSsoLogin()}
            >
              <KeyRound size={17} strokeWidth={2.2} aria-hidden="true" />
              <span>{t("auth.login.sso")}</span>
            </button>
          </div>
        ) : null}

        <div className="auth-footer">{t("auth.login.contactAdmin")}</div>
      </div>
    </section>
  );
}
