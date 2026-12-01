"use client";

import { Bot, MessageSquare, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { useDialog } from "@/components/ui/confirm-dialog";
import { useI18n } from "@/i18n/i18n-provider";
import {
  communityApi,
  type AICommentReplyHistoryItem,
  type AICommentReplyStatus,
} from "@/lib/api/community";
import { errorMessage } from "@/lib/api/client";

const PAGE_SIZE = 50;
type StatusFilter = AICommentReplyStatus | "all";

const STATUS_KEYS = {
  queued: "admin.aiCommentReplies.queued",
  processing: "admin.aiCommentReplies.processing",
  replied: "admin.aiCommentReplies.replied",
  skipped: "admin.aiCommentReplies.skipped",
  failed: "admin.aiCommentReplies.failed",
  rate_limited: "admin.aiCommentReplies.rateLimited",
  unavailable: "admin.aiCommentReplies.unavailable",
  reply_removed: "admin.aiCommentReplies.replyRemoved",
} as const satisfies Record<AICommentReplyStatus, string>;

export function AdminAICommentRepliesPanel() {
  const { t, intlLocale } = useI18n();
  const { confirm } = useDialog();
  const [history, setHistory] = useState<AICommentReplyHistoryItem[]>([]);
  const [status, setStatus] = useState<StatusFilter>("all");
  const [offset, setOffset] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [error, setError] = useState("");

  const loadPage = useCallback(
    async (nextOffset: number) => {
      setLoading(true);
      setError("");
      try {
        const page = await communityApi.listAdminAICommentReplies(
          nextOffset,
          PAGE_SIZE,
          status === "all" ? undefined : status,
        );
        setHistory(page.history);
        setHasMore(page.hasMore);
        setOffset(nextOffset);
      } catch (reason) {
        setError(errorMessage(reason, t("admin.aiCommentReplies.loadError")));
      } finally {
        setLoading(false);
      }
    },
    [status, t],
  );

  useEffect(() => {
    void loadPage(0);
  }, [loadPage]);

  async function removeReply(item: AICommentReplyHistoryItem) {
    if (
      !(await confirm({
        title: t("admin.aiCommentReplies.removeTitle"),
        message: t("admin.aiCommentReplies.removeConfirm"),
        confirmLabel: t("common.delete"),
        tone: "danger",
      }))
    ) {
      return;
    }

    setDeleting(item.id);
    setError("");
    try {
      const updated = await communityApi.removeAdminAICommentReply(item.id);
      setHistory((items) =>
        status === "replied"
          ? items.filter((entry) => entry.id !== updated.id)
          : items.map((entry) => (entry.id === updated.id ? updated : entry)),
      );
    } catch (reason) {
      setError(errorMessage(reason, t("admin.aiCommentReplies.removeError")));
    } finally {
      setDeleting(null);
    }
  }

  function formatDate(value: string) {
    return new Intl.DateTimeFormat(intlLocale, {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(new Date(value));
  }

  return (
    <section className="admin-ai-comment-replies">
      <div className="admin-subpanel-head">
        <h2>{t("admin.aiCommentReplies.title")}</h2>
        {history.length > 0 ? <span className="training-group-count">{history.length}</span> : null}
      </div>
      <p className="feed-note">{t("admin.aiCommentReplies.historyNote")}</p>

      <label className="admin-ai-comment-filter">
        <span>{t("admin.aiCommentReplies.filterLabel")}</span>
        <select
          className="ui-select"
          value={status}
          onChange={(event) => setStatus(event.target.value as StatusFilter)}
        >
          <option value="all">{t("admin.aiCommentReplies.all")}</option>
          {(Object.keys(STATUS_KEYS) as AICommentReplyStatus[]).map((value) => (
            <option key={value} value={value}>
              {t(STATUS_KEYS[value])}
            </option>
          ))}
        </select>
      </label>

      {error ? (
        <p className="form-error" role="alert">
          {error}
        </p>
      ) : null}
      {error ? (
        <Button variant="secondary" onClick={() => void loadPage(offset)}>
          {t("common.retry")}
        </Button>
      ) : null}
      {loading ? <p className="feed-note">{t("common.loading")}</p> : null}
      {!loading && !error && history.length === 0 ? (
        <div className="feed-empty-card admin-empty-inline">
          <span className="feed-empty-icon" aria-hidden="true">
            <MessageSquare size={22} />
          </span>
          <strong>{t("admin.aiCommentReplies.empty")}</strong>
        </div>
      ) : null}

      <div className="admin-list">
        {history.map((item) => (
          <article className="admin-ai-comment-item admin-card-row" key={item.id}>
            <header className="admin-ai-comment-head">
              <span className="admin-user-initial" aria-hidden="true">
                <Bot size={17} />
              </span>
              <div className="admin-user-meta">
                <div className="admin-user-name-row">
                  <strong>{item.commenterName}</strong>
                  <span
                    className={`admin-status-pill ${
                      item.status === "replied"
                        ? "is-success"
                        : item.status === "skipped"
                          ? "is-muted"
                          : item.status === "reply_removed" ||
                              item.status === "queued" ||
                              item.status === "processing"
                            ? "is-warning"
                            : "is-danger"
                    }`}
                  >
                    {t(STATUS_KEYS[item.status])}
                  </span>
                </div>
                <time dateTime={item.createdAt}>{formatDate(item.createdAt)}</time>
              </div>
              {item.status === "replied" ? (
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  icon={Trash2}
                  className="admin-row-action is-danger-hover"
                  loading={deleting === item.id}
                  disabled={deleting !== null}
                  onClick={() => void removeReply(item)}
                >
                  {t("admin.aiCommentReplies.removeReply")}
                </Button>
              ) : null}
            </header>

            <div className="admin-ai-comment-detail">
              <div>
                <strong>{t("admin.aiCommentReplies.comment")}</strong>
                <p>{item.commentContent}</p>
              </div>
              <details>
                <summary>{t("admin.aiCommentReplies.postContext")}</summary>
                <p>{item.postContent}</p>
              </details>
              <div>
                <strong>{t("admin.aiCommentReplies.decisionReason")}</strong>
                <p>{item.reason}</p>
              </div>
              {item.replyContent ? (
                <div className="admin-ai-comment-reply">
                  <strong>{t("admin.aiCommentReplies.aiReply")}</strong>
                  <p>{item.replyContent}</p>
                </div>
              ) : null}
              {item.sourceUrls.length ? (
                <div>
                  <strong>{t("admin.aiCommentReplies.sources")}</strong>
                  <ul>
                    {item.sourceUrls.map((url) => (
                      <li key={url}>
                        <a href={url} target="_blank" rel="noreferrer">
                          {url}
                        </a>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </div>
          </article>
        ))}
      </div>
      {(offset > 0 || hasMore) ? (
        <div className="admin-pagination">
          {offset > 0 ? (
            <Button
              variant="secondary"
              disabled={loading}
              onClick={() => void loadPage(Math.max(0, offset - PAGE_SIZE))}
            >
              {t("admin.previous")}
            </Button>
          ) : null}
          {hasMore ? (
            <Button
              variant="secondary"
              disabled={loading}
              onClick={() => void loadPage(offset + PAGE_SIZE)}
            >
              {t("admin.next")}
            </Button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
