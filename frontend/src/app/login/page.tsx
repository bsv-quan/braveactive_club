import { LoginForm } from "@/components/auth/login-form";
import { AppShell } from "@/components/layout/app-shell";
import { safeNextPath } from "@/lib/safe-redirect";

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string; sso_error?: string; sso_migration?: string }>;
}) {
  const { next, sso_error: ssoError, sso_migration: ssoMigration } = await searchParams;
  return (
    <AppShell>
      <LoginForm
        nextPath={safeNextPath(next)}
        ssoError={ssoError}
        ssoMigrationRequired={ssoMigration === "required"}
      />
    </AppShell>
  );
}
