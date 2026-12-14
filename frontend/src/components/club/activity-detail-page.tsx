"use client";

import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ArrowLeft, CalendarDays, Clock, MapPin, MessageCircle, MoreHorizontal, Pencil, Repeat, Settings, Trash2, User, Users } from "lucide-react";
import { activityParticipantCount, ownActivityParticipant, upcomingDayOffset, type ActivityComment, type ClubActivity } from "@/lib/activities";
import { useAuth } from "@/components/auth/auth-provider";
import { useDialog } from "@/components/ui/confirm-dialog";
import { ClubFooter, ClubHeader } from "@/components/layout/site-chrome";
import { ModalFrame } from "@/components/club/activity-modals";
import { ActivitySlackSettings } from "@/components/club/activity-slack-settings";
import { ActivityGuests } from "@/components/club/activity-guests";
import { EmojiTextField } from "@/components/ui/emoji-text-field";
import { useI18n } from "@/i18n/i18n-provider";
import { apiJson, errorMessage } from "@/lib/api/client";
import {
  categoryColor,
  categoryLabel,
  dateKey,
  formatDate,
  mondayIndex,
  repeatIntervalKeys,
  weekdayShortKeys,
} from "@/lib/club-ui";
import type { KeyboardEvent as ReactKeyboardEvent } from "react";

type ActivityResponse = {
  activity: ClubActivity;
  occurrences: ClubActivity[];
  canManage: boolean;
};

function localDateTime(value: string | null) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function submitChatOnEnter(
  event: ReactKeyboardEvent<HTMLInputElement | HTMLTextAreaElement>,
) {
  if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
    event.preventDefault();
    event.currentTarget.form?.requestSubmit();
  }
}

export default function ActivityDetailPage({
  activityId,
}: {
  activityId: string;
}) {
  const { t, intlLocale } = useI18n();
  const { confirm, alert } = useDialog();
  const { user } = useAuth();
  const pathname = usePathname();
  const router = useRouter();
  const loginHref = `/login?next=${encodeURIComponent(pathname)}`;
  const tRef = useRef(t);
  useEffect(() => {
    tRef.current = t;
  }, [t]);
  const [activity, setActivity] = useState<ClubActivity | null>(null);
  const [activities, setActivities] = useState<ClubActivity[]>([]);
  const [loading, setLoading] = useState(true);
  const [pageError, setPageError] = useState("");
  const [refreshError, setRefreshError] = useState("");
  const [joinError, setJoinError] = useState("");
  const [joinLoading, setJoinLoading] = useState(false);
  const [guestCount, setGuestCount] = useState(0);
  const [showRepeatDatePicker, setShowRepeatDatePicker] = useState(false);
  const [selectedOccurrenceIds, setSelectedOccurrenceIds] = useState<string[]>([]);
  const [message, setMessage] = useState("");
  const [chatError, setChatError] = useState("");
  const [chatLoading, setChatLoading] = useState(false);
  const [chatMenu, setChatMenu] = useState<{ comment: ActivityComment; top: number; left: number; openUp: boolean } | null>(null);
  const [editingCommentId, setEditingCommentId] = useState<string | null>(null);
  const [editMessage, setEditMessage] = useState("");
  const [commentLoading, setCommentLoading] = useState(false);
  const [actionError, setActionError] = useState("");
  const [actionLoading, setActionLoading] = useState(false);
  const [canManage, setCanManage] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [editError, setEditError] = useState("");
  const [editLoading, setEditLoading] = useState(false);
  const chatRef = useRef<HTMLDivElement>(null);
  const scrollChatAfterSend = useRef(false);
  const sendingChat = useRef(false);
  const chatVersion = useRef(0);

  const loadActivity = useCallback(async () => {
    const version = chatVersion.current;
    const data = await apiJson<ActivityResponse>(`/api/activities/${encodeURIComponent(activityId)}`, {
      cache: "no-store",
    });
    if (!data.activity) throw new Error(tRef.current("club.detail.errors.notFound"));
    setActivities(data.occurrences);
    setActivity((current) =>
      current && version !== chatVersion.current
        ? { ...data.activity, comments: current.comments }
        : data.activity,
    );
    setCanManage(data.canManage);
    if (data.activity.id !== activityId) {
      router.replace(`/activities/${encodeURIComponent(data.activity.id)}`, { scroll: false });
    }
    setPageError("");
    setRefreshError("");
  }, [activityId, router]);

  useEffect(() => {
    let active = true;
    const refresh = async (initial: boolean) => {
      if (initial) setLoading(true);
      try {
        await loadActivity();
      } catch (error) {
        if (active) {
          const message = errorMessage(error, tRef.current("club.detail.errors.load"));
          if (initial) setPageError(message);
          else setRefreshError(message);
        }
      } finally {
        if (active && initial) setLoading(false);
      }
    };

    void refresh(true);
    // Skip polling while the tab is hidden to avoid needless requests.
    const intervalId = window.setInterval(() => {
      if (!document.hidden) void refresh(false);
    }, 5000);
    return () => {
      active = false;
      window.clearInterval(intervalId);
    };
  }, [loadActivity]);

  useEffect(() => {
    if (scrollChatAfterSend.current && chatRef.current) {
      chatRef.current.scrollTop = chatRef.current.scrollHeight;
      scrollChatAfterSend.current = false;
    }
  }, [activity?.comments?.length]);

  useEffect(() => {
    if (!settingsOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !editLoading && !actionLoading) setSettingsOpen(false);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [settingsOpen, editLoading, actionLoading]);

  async function joinActivity(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activity) return;
    const targetOccurrenceIds = activity.recurrenceSeriesId
      ? selectedOccurrenceIds
      : [activity.id];
    if (!targetOccurrenceIds.length) {
      setJoinError(t("club.detail.errors.pickDay"));
      return;
    }
    setJoinError("");
    setJoinLoading(true);
    let completedRegistrations = 0;
    try {
      for (const occurrenceId of targetOccurrenceIds) {
        const data = await apiJson<{ name?: string }>(
          `/api/activities/${occurrenceId}/join`,
          { method: "POST", json: { guestCount } },
        );
        if (!data.name) throw new Error(t("club.detail.errors.joinNotConfirmed"));
        completedRegistrations += 1;
        setSelectedOccurrenceIds((current) =>
          current.filter((id) => id !== occurrenceId),
        );
      }
      setSelectedOccurrenceIds([]);
      setGuestCount(0);
      try {
        await loadActivity();
      } catch (error) {
        setRefreshError(errorMessage(error, t("club.detail.errors.load")));
      }
    } catch (error) {
      const failure = errorMessage(error, t("club.detail.errors.joinFailed"));
      setJoinError(
        completedRegistrations
          ? `${t("club.detail.errors.joinPartialFailed", { count: completedRegistrations })} ${failure}`
          : failure,
      );
    } finally {
      setJoinLoading(false);
    }
  }

  async function updateGuests(occurrenceId: string, count: number) {
    setJoinError("");
    setJoinLoading(true);
    try {
      await apiJson(`/api/activities/${occurrenceId}/join`, { method: "PATCH", json: { guestCount: count } });
      await loadActivity();
    } catch (error) {
      setJoinError(errorMessage(error, t("club.detail.join.guestUpdateFailed")));
    } finally {
      setJoinLoading(false);
    }
  }

  async function leaveOwnActivity(occurrenceId = activity?.id) {
    if (!activity || !occurrenceId) return;
    setJoinError("");
    setJoinLoading(true);
    try {
      await apiJson(`/api/activities/${occurrenceId}/join`, { method: "DELETE" });
      setSelectedOccurrenceIds((current) =>
        current.filter((id) => id !== occurrenceId),
      );
      await loadActivity();
    } catch (error) {
      setJoinError(errorMessage(error, t("club.detail.errors.leaveFailed")));
    } finally {
      setJoinLoading(false);
    }
  }

  async function sendMessage(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activity || sendingChat.current) return;
    const content = message.trim();
    if (!content) return;
    sendingChat.current = true;
    setChatError("");
    setChatLoading(true);
    try {
      const data = await apiJson<{ comment?: ActivityComment }>(
        `/api/activities/${activity.id}/comments`,
        { method: "POST", json: { message: content } },
      );
      const createdComment = data.comment;
      if (!createdComment) throw new Error(t("club.detail.errors.noMessage"));
      chatVersion.current += 1;
      scrollChatAfterSend.current = true;
      setActivity((current) =>
        current
          ? {
              ...current,
              comments: current.comments?.some((item) => item.id === createdComment.id)
                ? current.comments
                : [...(current.comments ?? []), createdComment],
            }
          : current,
      );
      setMessage((current) => current.trim() === content ? "" : current);
    } catch (error) {
      setChatError(errorMessage(error, t("club.detail.errors.sendFailed")));
    } finally {
      sendingChat.current = false;
      setChatLoading(false);
    }
  }

  async function saveComment(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activity || !editingCommentId || !editMessage.trim() || commentLoading) return;
    setCommentLoading(true);
    setChatError("");
    try {
      const data = await apiJson<{ comment: ActivityComment }>(
        `/api/activities/${activity.id}/comments/${editingCommentId}`,
        { method: "PATCH", json: { message: editMessage.trim() } },
      );
      chatVersion.current += 1;
      setActivity((current) => current ? {
        ...current,
        comments: current.comments?.map((item) => item.id === data.comment.id ? data.comment : item),
      } : current);
      setEditingCommentId(null);
    } catch (error) {
      setChatError(errorMessage(error, t("club.detail.chat.updateFailed")));
    } finally {
      setCommentLoading(false);
    }
  }

  useEffect(() => {
    if (!chatMenu) return;
    const close = () => setChatMenu(null);
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.closest(".activity-chat-floating-menu") || target?.closest(".activity-chat-menu-trigger")) return;
      close();
    };
    const chatEl = chatRef.current;
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("scroll", close, true);
    chatEl?.addEventListener("scroll", close);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("scroll", close, true);
      chatEl?.removeEventListener("scroll", close);
    };
  }, [chatMenu]);

  function openChatMenu(comment: ActivityComment, button: HTMLButtonElement) {
    if (chatMenu?.comment.id === comment.id) {
      setChatMenu(null);
      return;
    }
    const rect = button.getBoundingClientRect();
    const menuWidth = 148;
    const menuHeight = 84;
    const openUp = rect.bottom + menuHeight + 12 > window.innerHeight;
    const left = Math.max(12, Math.min(rect.right - menuWidth, window.innerWidth - menuWidth - 12));
    const top = openUp ? Math.max(12, rect.top - 6) : rect.bottom + 6;
    setChatMenu({ comment, top, left, openUp });
  }

  function formatChatDayLabel(date: Date, now: Date) {
    const startOfTarget = new Date(date.getFullYear(), date.getMonth(), date.getDate());
    const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const diffDays = Math.round((startOfTarget.getTime() - startOfToday.getTime()) / 86_400_000);
    if (diffDays === 0 || diffDays === -1) {
      try {
        const label = new Intl.RelativeTimeFormat(intlLocale, { numeric: "auto" }).format(diffDays, "day");
        return label.charAt(0).toUpperCase() + label.slice(1);
      } catch {
        // fallback below
      }
    }
    return formatDate(date, intlLocale, {
      weekday: "short",
      day: "numeric",
      month: "short",
      ...(date.getFullYear() !== now.getFullYear() ? { year: "numeric" } : {}),
    });
  }

  async function deleteComment(comment: ActivityComment) {
    if (!activity || commentLoading) return;
    setChatMenu(null);
    setCommentLoading(true);
    setChatError("");
    try {
      await apiJson(`/api/activities/${activity.id}/comments/${comment.id}`, { method: "DELETE" });
      chatVersion.current += 1;
      setActivity((current) => current ? {
        ...current,
        comments: current.comments?.filter((item) => item.id !== comment.id),
      } : current);
      if (editingCommentId === comment.id) setEditingCommentId(null);
    } catch (error) {
      setChatError(errorMessage(error, t("club.detail.chat.deleteFailed")));
    } finally {
      setCommentLoading(false);
    }
  }

  async function removeParticipant(
    name: string,
    occurrenceId = activity?.id,
  ) {
    if (
      !activity ||
      !(await confirm({
        title: t("common.confirmTitle"),
        message: t("club.detail.confirm.removeParticipant", { name }),
        confirmLabel: t("common.delete"),
        tone: "danger",
      }))
    ) {
      return;
    }
    if (!occurrenceId) return;
    setActionError("");
    setActionLoading(true);
    try {
      await apiJson(`/api/activities/${occurrenceId}/join`, {
        method: "DELETE",
      });
      await loadActivity();
    } catch (error) {
      setActionError(errorMessage(error, t("club.detail.errors.removeFailed")));
    } finally {
      setActionLoading(false);
    }
  }

  async function deleteActivity() {
    if (
      !activity ||
      !(await confirm({
        title: activity.recurrenceSeriesId
          ? t("club.detail.deleteSeries")
          : t("club.detail.deleteActivity"),
        message: t("club.detail.confirm.deleteActivity", { title: activity.title }),
        confirmLabel: t("common.delete"),
        tone: "danger",
      }))
    ) {
      return;
    }
    setActionError("");
    setActionLoading(true);
    try {
      await apiJson(`/api/activities/${activity.id}`, { method: "DELETE" });
      window.location.assign("/activities");
    } catch (error) {
      setActionError(errorMessage(error, t("club.detail.errors.deleteFailed")));
      setActionLoading(false);
    }
  }

  async function editActivity(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activity) return;
    const form = new FormData(event.currentTarget);
    const date = String(form.get("date") ?? "");
    const parsedDate = new Date(date);
    if (!date || Number.isNaN(parsedDate.getTime())) {
      setEditError(t("club.detail.settings.invalidDate"));
      return;
    }
    setEditError("");
    setEditLoading(true);
    try {
      const data = await apiJson<{ activity: ClubActivity }>(`/api/activities/${activity.id}`, {
        method: "PATCH",
        json: {
          title: String(form.get("title") ?? ""),
          description: String(form.get("description") ?? ""),
          date: parsedDate.toISOString(),
          day: date.slice(0, 10),
        },
      });
      if (!data.activity.approved) {
        await alert({
          title: t("common.noticeTitle"),
          message: t("club.detail.settings.pending"),
          tone: "info",
        });
        window.location.assign("/activities");
        return;
      }
      await loadActivity();
      setSettingsOpen(false);
    } catch (error) {
      setEditError(errorMessage(error, t("club.detail.settings.saveError")));
    } finally {
      setEditLoading(false);
    }
  }

  const todayKey = dateKey(new Date());
  const recurringOccurrences = useMemo(
    () =>
      activity?.recurrenceSeriesId
        ? activities
            .filter(
              (item) =>
                item.recurrenceSeriesId === activity.recurrenceSeriesId &&
                (item.day ?? (item.date ? dateKey(new Date(item.date)) : "")) >=
                  todayKey,
            )
            .sort((first, second) =>
              (first.day ?? first.date ?? "").localeCompare(
                second.day ?? second.date ?? "",
              ),
            )
        : [],
    [activities, activity?.recurrenceSeriesId, todayKey],
  );
  const occurrencesWithParticipants = recurringOccurrences.filter(
    (item) => item.participants.length > 0,
  );
  const totalRegistrations = activity
    ? activity.recurrenceSeriesId
      ? recurringOccurrences[0] ? activityParticipantCount(recurringOccurrences[0]) : 0
      : activityParticipantCount(activity)
    : 0;
  const heroDateObj =
    activity && !activity.recurrenceSeriesId && activity.date
      ? new Date(activity.date)
      : null;
  const heroDayOffset =
    activity && !activity.recurrenceSeriesId && (activity.day || activity.date)
      ? upcomingDayOffset(activity.day ?? dateKey(new Date(activity.date as string)))
      : -1;
  const heroUrgencyLabel =
    heroDayOffset === 0
      ? t("community.sideRail.todayBadge")
      : heroDayOffset === 1
        ? t("community.sideRail.tomorrowBadge")
        : heroDayOffset > 1 && heroDayOffset <= 7
          ? t("community.sideRail.inDaysBadge", { count: heroDayOffset })
          : null;

  return (
    <main>
      <div className="page-shell">
        <ClubHeader currentPage="activities" />
        <section className="event-detail-page">
          <Link className="event-detail-back" href="/activities">
            <ArrowLeft size={15} aria-hidden="true" /> {t("club.detail.back")}
          </Link>
          {loading ? (
            <div className="loading-panel">{t("club.detail.loading")}</div>
          ) : pageError ? (
            <div className="error-panel" role="alert">
              <span>{pageError}</span>
              <Link className="button-secondary" href="/activities">{t("club.detail.backToList")}</Link>
            </div>
          ) : activity ? (
            <>
              <header className="event-detail-hero">
                {heroDateObj ? (
                  <div className="event-hero-date" aria-hidden="true">
                    <span className="agenda-date-weekday">
                      {t(weekdayShortKeys[mondayIndex(heroDateObj)])}
                    </span>
                    <strong className="agenda-date-day">
                      {formatDate(heroDateObj, intlLocale, { day: "2-digit" })}
                    </strong>
                    <span className="agenda-date-month">
                      {formatDate(heroDateObj, intlLocale, { month: "short" })}
                    </span>
                  </div>
                ) : (
                  <div
                    className={`event-hero-icon${activity.recurrenceSeriesId ? " is-repeat" : ""}`}
                    aria-hidden="true"
                  >
                    {activity.recurrenceSeriesId ? <Repeat size={26} /> : <CalendarDays size={26} />}
                  </div>
                )}

                <div className="event-hero-copy">
                  <div className="agenda-card-tags">
                    <span className={`category-label ${categoryColor(activity.category)}`}>
                      {activity.kind === "quick-signup"
                        ? t("club.categories.quickSignup")
                        : categoryLabel(t, activity.category)}
                    </span>
                    {heroUrgencyLabel ? (
                      <span
                        className={`agenda-urgency-pill${
                          heroDayOffset === 0 ? " is-today" : heroDayOffset === 1 ? " is-soon" : ""
                        }`}
                      >
                        {heroUrgencyLabel}
                      </span>
                    ) : null}
                    {activity.recurrenceSeriesId && activity.repeat ? (
                      <span className="agenda-repeat-pill">
                        <Repeat size={11} aria-hidden="true" />
                        {t("club.repeat.label", {
                          interval: t(repeatIntervalKeys[activity.repeat.interval]),
                        })}
                      </span>
                    ) : null}
                  </div>
                  <h1>{activity.title}</h1>
                  <div className="event-hero-meta">
                    <span>
                      <Clock size={14} aria-hidden="true" />
                      {activity.recurrenceSeriesId && activity.repeat
                        ? t("club.repeat.label", {
                            interval: t(repeatIntervalKeys[activity.repeat.interval]),
                          })
                        : activity.scheduleType === "poll" || !activity.date
                          ? t("club.detail.scheduleUndecided")
                          : formatDate(new Date(activity.date), intlLocale, {
                              weekday: "long",
                              day: "numeric",
                              month: "long",
                              year: "numeric",
                              ...(activity.kind === "quick-signup"
                                ? {}
                                : { hour: "2-digit", minute: "2-digit" }),
                            })}
                    </span>
                    {activity.location ? (
                      <span>
                        <MapPin size={14} aria-hidden="true" /> {activity.location}
                      </span>
                    ) : null}
                    <span>
                      <User size={14} aria-hidden="true" />{" "}
                      {t("club.detail.createdBy", { name: activity.creator })}
                    </span>
                  </div>
                </div>

                {user && canManage ? (
                  <button
                    className="button-secondary event-settings-btn"
                    type="button"
                    onClick={() => {
                      setEditError("");
                      setActionError("");
                      setSettingsOpen(true);
                    }}
                  >
                    <Settings size={15} aria-hidden="true" /> {t("club.detail.settings.open")}
                  </button>
                ) : null}
              </header>

              {settingsOpen && canManage && (
                <ModalFrame
                  labelledBy="activity-settings-title"
                  closeDisabled={editLoading || actionLoading}
                  onClose={() => setSettingsOpen(false)}
                >
                  <h2 id="activity-settings-title">{t("club.detail.settings.title")}</h2>
                  {activity.recurrenceSeriesId || activity.scheduleType !== "scheduled" ? (
                    <p className="modal-intro">{t("club.detail.settings.unsupported")}</p>
                  ) : (
                    <form className="activity-form" onSubmit={editActivity}>
                      <label htmlFor="edit-activity-title">{t("club.modals.create.titleLabel")}</label>
                      <input id="edit-activity-title" name="title" defaultValue={activity.title} minLength={3} maxLength={120} required />
                      <label htmlFor="edit-activity-description">{t("club.modals.create.descriptionLabel")}</label>
                      <textarea id="edit-activity-description" name="description" defaultValue={activity.description} minLength={5} maxLength={1000} rows={4} required />
                      <label htmlFor="edit-activity-date">{t("club.modals.create.dateLabel")}</label>
                      <input id="edit-activity-date" name="date" type="datetime-local" defaultValue={localDateTime(activity.date)} required />
                      {editError && <p className="modal-error" role="alert">{editError}</p>}
                      <button className="button-primary modal-submit" type="submit" disabled={editLoading || actionLoading}>
                        {editLoading ? t("club.detail.settings.saving") : t("club.detail.settings.save")}
                      </button>
                    </form>
                  )}
                  <ActivitySlackSettings activityId={activity.id} />
                  {actionError && <p className="modal-error" role="alert">{actionError}</p>}
                  <button className="button-secondary modal-submit" type="button" disabled={editLoading || actionLoading} onClick={() => void deleteActivity()}>
                    {activity.recurrenceSeriesId ? t("club.detail.deleteSeries") : t("club.detail.deleteActivity")}
                  </button>
                </ModalFrame>
              )}

              <div className="event-detail-layout">
                <section className="event-detail-main">
                  {refreshError && (
                    <p className="activity-refresh-error" role="status">
                      {t("club.detail.refreshError", { error: refreshError })}
                    </p>
                  )}

                  <section className="social-card event-detail-about">
                    <span className="section-kicker">{t("club.detail.about.kicker")}</span>
                    <p className="event-detail-description">
                      {activity.description || t("club.detail.about.defaultDescription")}
                    </p>
                    <div className="event-detail-stats">
                      <span>
                        <Users size={14} aria-hidden="true" />
                        <strong>{totalRegistrations}</strong> {t("club.detail.about.registrations")}
                      </span>
                      <span>
                        <MessageCircle size={14} aria-hidden="true" />
                        <strong>{activity.comments?.length ?? 0}</strong> {t("club.detail.about.messages")}
                      </span>
                    </div>
                  </section>

                  {activity.location ? (
                    <section className="social-card event-detail-map" aria-labelledby="activity-map-title">
                      <div className="event-detail-map-head">
                        <h2 id="activity-map-title">
                          <MapPin size={16} aria-hidden="true" /> {t("club.detail.locationMap")}
                        </h2>
                        <p>{activity.location}</p>
                      </div>
                      <iframe
                        title={t("club.detail.locationMap")}
                        src={`https://maps.google.com/maps?q=${encodeURIComponent(activity.location)}&output=embed`}
                        loading="lazy"
                        referrerPolicy="no-referrer-when-downgrade"
                      />
                    </section>
                  ) : null}

                  <section className="social-card activity-chat-card">
                    <div className="social-card-heading">
                      <div>
                        <span className="section-kicker">{t("club.detail.chat.kicker")}</span>
                        <h2>{t("club.detail.chat.title")}</h2>
                      </div>
                      <span className="activity-chat-live"><i /> {t("club.detail.chat.live")}</span>
                    </div>
                    <div className="activity-chat-messages" aria-live="polite" ref={chatRef}>
                      {activity.comments?.length ? (() => {
                        const now = new Date();
                        const sortedComments = [...activity.comments].sort((first, second) =>
                          first.createdAt.localeCompare(second.createdAt),
                        );
                        return sortedComments.map((comment, index) => {
                          const createdDate = new Date(comment.createdAt);
                          const currentDayKey = dateKey(createdDate);
                          const prevComment = index > 0 ? sortedComments[index - 1] : null;
                          const prevDayKey = prevComment ? dateKey(new Date(prevComment.createdAt)) : null;
                          const showDateDivider = currentDayKey !== prevDayKey;
                          const isOwn = Boolean(user && comment.authorId === user.id);
                          const sameAuthorAsPrev = Boolean(
                            !showDateDivider && prevComment && prevComment.authorId === comment.authorId,
                          );

                          return (
                            <Fragment key={comment.id}>
                              {showDateDivider ? (
                                <div className="activity-chat-date-divider" role="separator">
                                  <span>{formatChatDayLabel(createdDate, now)}</span>
                                </div>
                              ) : null}
                              <div
                                className={`activity-chat-row${isOwn ? " is-own" : ""}${sameAuthorAsPrev ? " is-grouped" : ""}`}
                              >
                                {isOwn && editingCommentId !== comment.id ? (
                                  <button
                                    type="button"
                                    className={`activity-chat-menu-trigger${chatMenu?.comment.id === comment.id ? " is-open" : ""}`}
                                    aria-label={t("community.comments.moreActions")}
                                    aria-expanded={chatMenu?.comment.id === comment.id}
                                    onClick={(event) => openChatMenu(comment, event.currentTarget)}
                                  >
                                    <MoreHorizontal size={15} aria-hidden="true" />
                                  </button>
                                ) : null}
                                <article
                                  className={`activity-chat-message${isOwn ? " is-own" : ""}`}
                                >
                                  {!sameAuthorAsPrev ? (
                                    <strong className="activity-chat-author">
                                      {comment.authorName ?? t("club.detail.chat.unknownAuthor")}
                                    </strong>
                                  ) : null}
                                  {editingCommentId === comment.id ? (
                                    <form className="activity-chat-edit" onSubmit={saveComment}>
                                      <EmojiTextField
                                        aria-label={t("club.detail.chat.messageLabel")}
                                        value={editMessage}
                                        onChange={setEditMessage}
                                        maxLength={1000}
                                        rows={2}
                                        multiline
                                        autoFocus
                                        onKeyDown={submitChatOnEnter}
                                      />
                                      <div className="comment-edit-actions">
                                        <button type="button" disabled={commentLoading} onClick={() => setEditingCommentId(null)}>
                                          {t("community.comments.cancelEdit")}
                                        </button>
                                        <button type="submit" disabled={commentLoading || !editMessage.trim()}>
                                          {commentLoading ? t("community.comments.saving") : t("community.comments.save")}
                                        </button>
                                      </div>
                                    </form>
                                  ) : (
                                    <p>{comment.message}</p>
                                  )}
                                  <time dateTime={comment.createdAt}>
                                    {formatDate(createdDate, intlLocale, {
                                      hour: "2-digit",
                                      minute: "2-digit",
                                    })}
                                  </time>
                                </article>
                              </div>
                            </Fragment>
                          );
                        });
                      })() : (
                        <p className="activity-chat-empty">{t("club.detail.chat.empty")}</p>
                      )}
                    </div>
                    {chatMenu ? (
                      <div
                        className={`comment-menu activity-chat-floating-menu${chatMenu.openUp ? " is-up" : ""}`}
                        style={{ top: chatMenu.top, left: chatMenu.left }}
                        role="menu"
                      >
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            setEditMessage(chatMenu.comment.message);
                            setEditingCommentId(chatMenu.comment.id);
                            setChatMenu(null);
                          }}
                        >
                          <Pencil size={14} aria-hidden="true" /> {t("community.comments.edit")}
                        </button>
                        <button
                          type="button"
                          role="menuitem"
                          className="is-danger"
                          disabled={commentLoading}
                          onClick={() => void deleteComment(chatMenu.comment)}
                        >
                          <Trash2 size={14} aria-hidden="true" /> {t("community.comments.delete")}
                        </button>
                      </div>
                    ) : null}
                    {user ? (
                      <>
                        {chatError && <p className="modal-error" role="alert">{chatError}</p>}
                        <form className="activity-chat-form" onSubmit={sendMessage}>
                          <EmojiTextField
                            aria-label={t("club.detail.chat.messageLabel")}
                            value={message}
                            onChange={setMessage}
                            placeholder={t("club.detail.chat.placeholder")}
                            maxLength={1000}
                            rows={1}
                            multiline
                            autoResize
                            onKeyDown={submitChatOnEnter}
                          />
                          <button className="button-primary" type="submit" disabled={chatLoading || !message.trim()}>
                            {chatLoading ? t("club.detail.chat.sending") : t("club.detail.chat.send")}
                          </button>
                        </form>
                      </>
                    ) : null}
                  </section>
                </section>

                <aside className="event-detail-sidebar">
                  {!user ? (
                    <section className="social-card event-detail-join-card">
                      <span className="section-kicker">{t("club.auth.loginRequired")}</span>
                      <Link className="button-primary event-join-full" href={loginHref}>
                        {t("club.auth.login")}
                      </Link>
                    </section>
                  ) : activity.recurrenceSeriesId ? (
                    <section className="social-card event-detail-join-card">
                      <div>
                        <span className="section-kicker">{t("club.detail.join.kicker")}</span>
                        <h2>{t("club.detail.join.pickDayTitle")}</h2>
                        <p className="repeat-join-help">
                          {t("club.detail.join.pickDayHelp")}
                        </p>
                      </div>
                      <button
                        className="button-primary event-join-full"
                        type="button"
                        aria-expanded={showRepeatDatePicker}
                        onClick={() => {
                          setShowRepeatDatePicker((current) => !current);
                          setSelectedOccurrenceIds([]);
                          setJoinError("");
                        }}
                      >
                        {showRepeatDatePicker ? t("club.detail.join.hideDates") : t("club.detail.join.register")}
                      </button>
                      {showRepeatDatePicker && (
                        <div className="repeat-date-picker">
                          {recurringOccurrences.length ? (
                            recurringOccurrences.map((occurrence) => {
                              const occurrenceDay =
                                occurrence.day ??
                                dateKey(new Date(occurrence.date as string));
                              const selected = selectedOccurrenceIds.includes(
                                occurrence.id,
                              );
                              const own = ownActivityParticipant(occurrence, user);
                              const registered = Boolean(own);
                              return (
                                <div
                                  className={`repeat-date-option ${selected ? "selected" : ""}`}
                                  key={occurrence.id}
                                >
                                  <div>
                                    <strong>
                                      {formatDate(
                                        new Date(`${occurrenceDay}T00:00:00`),
                                        intlLocale,
                                        {
                                          weekday: "short",
                                          day: "numeric",
                                          month: "short",
                                        },
                                      )}
                                    </strong>
                                    <span>
                                      {occurrence.participants.length
                                        ? t("club.detail.join.registeredCount", { count: activityParticipantCount(occurrence) })
                                        : t("club.detail.join.noRegistered")}
                                    </span>
                                  </div>
                                  {registered ? (
                                    <button
                                      className="button-secondary"
                                      type="button"
                                      disabled={joinLoading}
                                      onClick={() => void leaveOwnActivity(occurrence.id)}
                                    >
                                      {joinLoading ? t("club.detail.join.registering") : t("club.detail.join.cancelRegistration")}
                                    </button>
                                  ) : (
                                    <button
                                      className={selected ? "repeat-date-cancel" : "button-primary"}
                                      type="button"
                                      aria-pressed={selected}
                                      disabled={joinLoading}
                                      onClick={() => {
                                        setSelectedOccurrenceIds((current) =>
                                          selected
                                            ? current.filter((id) => id !== occurrence.id)
                                            : [...current, occurrence.id],
                                        );
                                        setJoinError("");
                                      }}
                                    >
                                      {selected
                                        ? t("club.detail.join.cancelSelection")
                                        : t("club.detail.join.chooseDay")}
                                    </button>
                                  )}
                                  {own && (own.userId ? (
                                    <ActivityGuests value={own.guestCount} disabled={joinLoading} onChange={(count) => void updateGuests(occurrence.id, count)} />
                                  ) : <p className="activity-guests-legacy">{t("club.detail.join.legacyGuests")}</p>)}
                                </div>
                              );
                            })
                          ) : (
                            <p className="social-empty-members">
                              {t("club.detail.join.noUpcoming")}
                            </p>
                          )}
                        </div>
                      )}
                      {selectedOccurrenceIds.length > 0 && (
                        <form className="activity-form repeat-join-form" onSubmit={joinActivity}>
                          <div className="event-join-confirm">
                            <span className="activity-join-account">
                              {t("club.detail.join.asAccount", { name: user.displayName })}
                            </span>
                            <ActivityGuests value={guestCount} disabled={joinLoading} onChange={setGuestCount} />
                            <button
                              className="button-primary event-join-full"
                              type="submit"
                              disabled={joinLoading}
                            >
                              {joinLoading ? t("club.detail.join.registering") : t("club.detail.join.confirm")}
                            </button>
                          </div>
                        </form>
                      )}
                      {joinError && <p className="modal-error" role="alert">{joinError}</p>}
                    </section>
                  ) : (
                    <form className="social-card event-detail-join-card" onSubmit={joinActivity}>
                      <div>
                        <span className="section-kicker">{t("club.detail.join.kicker")}</span>
                        <h2>{t("club.detail.join.register")}</h2>
                      </div>
                      <span className="activity-join-account">
                        {t("club.detail.join.asAccount", { name: user?.displayName ?? "" })}
                      </span>
                      {ownActivityParticipant(activity, user) ? (
                        <>
                        {ownActivityParticipant(activity, user)?.userId ? (
                          <ActivityGuests value={ownActivityParticipant(activity, user)?.guestCount ?? 0} disabled={joinLoading} onChange={(count) => void updateGuests(activity.id, count)} />
                        ) : <p className="activity-guests-legacy">{t("club.detail.join.legacyGuests")}</p>}
                        <button
                          className="button-secondary event-join-full"
                          type="button"
                          disabled={joinLoading}
                          onClick={() => void leaveOwnActivity()}
                        >
                          {joinLoading
                            ? t("club.detail.join.registering")
                            : t("club.detail.join.cancelRegistration")}
                        </button>
                        </>
                      ) : (
                        <>
                        <ActivityGuests value={guestCount} disabled={joinLoading} onChange={setGuestCount} />
                        <button className="button-primary event-join-full" type="submit" disabled={joinLoading}>
                          {joinLoading ? t("club.detail.join.registering") : t("club.detail.join.join")}
                        </button>
                        </>
                      )}
                      {joinError && <p className="modal-error" role="alert">{joinError}</p>}
                    </form>
                  )}

                  <section className="social-card event-detail-roster">
                    <div className="social-card-heading">
                      <div>
                        <h2>
                          {activity.recurrenceSeriesId
                            ? t("club.detail.sidebar.daysWithRegistrations")
                            : t("club.detail.sidebar.participants")}
                        </h2>
                      </div>
                      <strong className="social-member-count">
                        {activity.recurrenceSeriesId
                          ? occurrencesWithParticipants.length
                          : activityParticipantCount(activity)}
                      </strong>
                    </div>
                    {activity.recurrenceSeriesId ? (
                      occurrencesWithParticipants.length ? (
                        <ul className="social-member-list repeat-participant-days">
                          {occurrencesWithParticipants.map((occurrence) => {
                            const occurrenceDay =
                              occurrence.day ??
                              dateKey(new Date(occurrence.date as string));
                            return (
                              <li
                                className="repeat-participant-day"
                                key={occurrence.id}
                              >
                                <div className="repeat-participant-day-head">
                                  <strong>
                                    {formatDate(
                                      new Date(`${occurrenceDay}T00:00:00`),
                                      intlLocale,
                                      {
                                        day: "numeric",
                                        month: "short",
                                        year: "numeric",
                                      },
                                    )}
                                  </strong>
                                  <span className="repeat-participant-count">
                                    <Users size={13} aria-hidden="true" />
                                    {t("club.detail.join.registeredCount", {
                                      count: activityParticipantCount(occurrence),
                                    })}
                                  </span>
                                </div>
                                <div className="repeat-participant-names">
                                  {occurrence.participants.map((participant) => (
                                    <div
                                      className={`repeat-participant-person${
                                        user && ownActivityParticipant(occurrence, user)?.name === participant
                                          ? " is-own"
                                          : ""
                                      }`}
                                      key={participant}
                                    >
                                      <span className="repeat-participant-avatar" aria-hidden="true">
                                        {participant.charAt(0).toLocaleUpperCase(intlLocale)}
                                      </span>
                                      <span className="repeat-participant-name">{participant}{(occurrence.participantDetails?.find((item) => item.name === participant)?.guestCount ?? 0) > 0 && ` +${occurrence.participantDetails?.find((item) => item.name === participant)?.guestCount}`}</span>
                                      {user && ownActivityParticipant(occurrence, user)?.name === participant && (
                                        <button
                                          className="remove-member-button is-cancel"
                                          type="button"
                                          aria-label={t("club.detail.sidebar.removeFromDay", { name: participant, day: occurrenceDay })}
                                          disabled={actionLoading}
                                          onClick={() =>
                                            void removeParticipant(
                                              participant,
                                              occurrence.id,
                                            )
                                          }
                                        >
                                          {t("club.detail.join.cancelMember")}
                                        </button>
                                      )}
                                    </div>
                                  ))}
                                </div>
                              </li>
                            );
                          })}
                        </ul>
                      ) : (
                        <p className="social-empty-members">
                          {t("club.detail.sidebar.noDays")}
                        </p>
                      )
                    ) : activity.participants.length ? (
                      <ul className="social-member-list">
                        {activity.participants.map((participant, index) => (
                          <li
                            className={
                              user && ownActivityParticipant(activity, user)?.name === participant
                                ? "is-own"
                                : undefined
                            }
                            key={`${activity.id}-${participant}`}
                          >
                            <span className={`member-avatar member-avatar-${index % 4}`}>
                              {participant.charAt(0).toLocaleUpperCase(intlLocale)}
                            </span>
                            <span>{participant}{(activity.participantDetails?.find((item) => item.name === participant)?.guestCount ?? 0) > 0 && ` +${activity.participantDetails?.find((item) => item.name === participant)?.guestCount}`}</span>
                            {user && ownActivityParticipant(activity, user)?.name === participant && <button
                              className="remove-member-button is-cancel"
                              type="button"
                              aria-label={t("club.detail.sidebar.removeFromActivity", { name: participant })}
                              disabled={actionLoading}
                              onClick={() => void removeParticipant(participant)}
                            >
                              {t("club.detail.join.cancelMember")}
                            </button>}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="social-empty-members">{t("club.detail.sidebar.noMembers")}</p>
                    )}
                    {actionError && <p className="modal-error" role="alert">{actionError}</p>}
                  </section>
                </aside>
              </div>
            </>
          ) : null}
        </section>
        <ClubFooter />
      </div>
    </main>
  );
}
