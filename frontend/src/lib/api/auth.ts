import { apiJson } from "./client";

export type AuthUser = {
  id: string;
  email: string;
  displayName: string;
  avatarUrl: string | null;
  role: "user" | "admin";
  mustChangePassword: boolean;
};

export type SessionResponse = {
  user: AuthUser | null;
  csrfToken: string | null;
};

export type LogoutResponse = {
  message: string;
  redirectUrl: string | null;
};

export const authApi = {
  me: () => apiJson<SessionResponse>("/api/auth/me", { cache: "no-store" }),
  ssoStatus: () => apiJson<{ enabled: boolean }>("/api/auth/sso/status", { cache: "no-store" }),
  confirmSsoMigration: () => apiJson<SessionResponse>("/api/auth/sso/migration/confirm", { method: "POST" }),
  cancelSsoMigration: () =>
    apiJson<{ message: string }>("/api/auth/sso/migration/cancel", { method: "POST" }),
  checkEmail: (email: string) => apiJson<{ allowed: boolean }>("/api/auth/check-email", { method: "POST", json: { email } }),
  login: (email: string, password: string) =>
    apiJson<SessionResponse>("/api/auth/login", { method: "POST", json: { email, password } }),
  changePassword: (password: string) =>
    apiJson<SessionResponse>("/api/auth/change-password", { method: "POST", json: { password } }),
  updateProfile: (displayName: string) =>
    apiJson<SessionResponse>("/api/auth/profile", {
      method: "PATCH",
      json: { displayName },
    }),
  uploadAvatar: (image: File) => {
    const form = new FormData();
    form.set("image", image);
    return apiJson<SessionResponse>("/api/auth/avatar", { method: "PUT", body: form });
  },
  removeAvatar: () => apiJson<SessionResponse>("/api/auth/avatar", { method: "DELETE" }),
  logout: () => apiJson<LogoutResponse>("/api/auth/logout", { method: "POST" }),
  forgotPassword: (email: string) =>
    apiJson<{ message: string }>("/api/auth/forgot-password", { method: "POST", json: { email } }),
};
