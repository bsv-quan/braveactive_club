"use client";

import { Check, Eye, MessageCircle, MoreHorizontal, Pencil, Send, ThumbsUp, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { useAuth } from "@/components/auth/auth-provider";
import { Button } from "@/components/ui/button";
import { useDialog } from "@/components/ui/confirm-dialog";
import { UserAvatar } from "@/components/ui/user-avatar";
import { EmojiTextField } from "@/components/ui/emoji-text-field";
import { communityApi, type CommentReaction, type PostComment } from "@/lib/api/community";
import { errorMessage } from "@/lib/api/client";
import { formatRelativeTime } from "@/lib/format";
import { useI18n } from "@/i18n/i18n-provider";
import { useFeedEvents } from "@/lib/use-feed-events";
import { usePresence } from "@/lib/use-presence";

type Props = {
  postId: string;
  loginNext?: string;
  /** Server-side comment count; a mismatch with the loaded list triggers a refresh (live updates). */
  commentCount: number;
  onCountChange: (count: number) => void;
};

/** Comment list and input for a single post; loaded lazily when first opened. */
export function CommentSection({ postId, commentCount, loginNext = "/community", onCountChange }: Props) {
  const { t, intlLocale } = useI18n();
  const { confirm } = useDialog();
  const { user } = useAuth();
  const [comments, setComments] = useState<PostComment[] | null>(null);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [savingEdit, setSavingEdit] = useState(false);
  const [replyingTo, setReplyingTo] = useState<string | null>(null);
  const [replyDraft, setReplyDraft] = useState("");
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const loadingRef = useRef(false);
  const commenterIds = (comments ?? []).map((comment) => comment.author.id);
  const presence = usePresence(commenterIds);

  useFeedEvents((event) => {
    if (event.type === "comment.created" && event.postId === postId) {
      setComments((current) =>
        current?.some((comment) => comment.id === event.comment.id)
          ? current
          : [...(current ?? []), event.comment],
      );
      onCountChange(Math.max(commentCount, event.commentCount));
    }
    if (event.type === "comment.updated" && event.postId === postId) {
      setComments((current) =>
        current?.map((comment) =>
          comment.id === event.comment.id
            ? {
                ...event.comment,
                likeCount: comment.likeCount,
                likedByMe: comment.likedByMe,
                eyesCount: comment.eyesCount,
                eyesByAi: comment.eyesByAi,
              }
            : comment,
        ) ?? current,
      );
    }
    if (event.type === "comment.deleted" && event.postId === postId) {
      setComments(
        (current) =>
          current?.filter(
            (comment) =>
              comment.id !== event.commentId && comment.parentCommentId !== event.commentId,
          ) ?? current,
      );
      onCountChange(Math.max(commentCount, event.commentCount));
    }
    if (event.type === "comment.reaction" && event.postId === postId) {
      setComments((current) =>
        current?.map((comment) => {
          if (comment.id !== event.commentId) return comment;
          const mine = event.userId === user?.id;
          return {
            ...comment,
            likeCount: event.reaction === "like" ? event.count : comment.likeCount,
            likedByMe:
              mine && event.reaction === "like" ? event.active : comment.likedByMe,
            eyesCount: event.reaction === "eyes" ? event.count : comment.eyesCount,
            eyesByAi:
              event.reaction === "eyes" && event.active ? true : comment.eyesByAi,
          };
        }) ?? current,
      );
    }
  }, undefined, true);

  useEffect(() => {
    if (loadingRef.current) return;
    if (comments !== null && comments.length === commentCount) return;
    loadingRef.current = true;
    communityApi
      .listComments(postId)
      .then(setComments)
      .catch(() => setError(t("community.comments.loadError")))
      .finally(() => {
        loadingRef.current = false;
      });
  }, [postId, commentCount, comments, t]);

  function submitOnEnter(event: ReactKeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      event.currentTarget.form?.requestSubmit();
    }
  }

  async function handleSubmit(
    event: FormEvent,
    parentCommentId: string | null = null,
  ) {
    event.preventDefault();
    const content = (parentCommentId ? replyDraft : draft).trim();
    if (!content) return;
    setSending(true);
    setError("");
    try {
      const result = await communityApi.addComment(postId, content, parentCommentId);
      setComments((current) =>
        current?.some((comment) => comment.id === result.comment.id)
          ? current
          : [...(current ?? []), result.comment],
      );
      onCountChange(result.commentCount);
      if (parentCommentId) {
        setReplyDraft("");
        setReplyingTo(null);
      } else {
        setDraft("");
      }
    } catch (err) {
      setError(errorMessage(err, t("common.genericError")));
    } finally {
      setSending(false);
    }
  }

  async function handleDelete(comment: PostComment) {
    if (
      !(await confirm({
        title: t("common.delete"),
        message: t("community.comments.deleteConfirm"),
        confirmLabel: t("common.delete"),
        tone: "danger",
      }))
    ) {
      return;
    }
    try {
      const result = await communityApi.deleteComment(postId, comment.id);
      setComments(
        (current) =>
          (current ?? []).filter(
            (item) => item.id !== comment.id && item.parentCommentId !== comment.id,
          ),
      );
      onCountChange(result.commentCount);
    } catch (err) {
      setError(errorMessage(err, t("common.genericError")));
    }
  }

  async function handleUpdate(commentId: string) {
    setSavingEdit(true);
    setError("");
    try {
      const updated = await communityApi.updateComment(postId, commentId, editDraft);
      setComments(
        (current) =>
          current?.map((comment) =>
            comment.id === commentId
              ? {
                  ...updated,
                  likeCount: comment.likeCount,
                  likedByMe: comment.likedByMe,
                  eyesCount: comment.eyesCount,
                  eyesByAi: comment.eyesByAi,
                }
              : comment,
          ) ?? current,
      );
      setEditingId(null);
    } catch (err) {
      setError(errorMessage(err, t("common.genericError")));
    } finally {
      setSavingEdit(false);
    }
  }

  async function toggleReaction(comment: PostComment) {
    try {
      const result = await communityApi.setCommentReaction(
        postId,
        comment.id,
        "like",
        !comment.likedByMe,
      );
      setComments((current) =>
        current?.map((item) =>
          item.id === comment.id
            ? {
                ...item,
                likeCount: result.reactionCount,
                likedByMe: result.reactedByMe,
              }
            : item,
        ) ?? current,
      );
    } catch (err) {
      setError(errorMessage(err, t("common.genericError")));
    }
  }

  return (
    <div className="comment-section">
      {comments === null && !error ? <p className="muted">{t("common.loading")}</p> : null}
      {comments?.length === 0 ? <p className="muted comment-empty-note">{t("community.comments.empty")}</p> : null}
      {comments && comments.length > 0 ? (
        <ul className="comment-list" role="list">
          {comments
            .filter((comment) => !comment.parentCommentId)
            .map((root) => {
              const thread = comments.filter((comment) => comment.parentCommentId === root.id);
              const renderComment = (comment: PostComment, isReply: boolean) => (
                <li key={comment.id} className={`comment-item${isReply ? " is-reply" : ""}`}>
                  <UserAvatar
                    name={comment.author.displayName}
                    avatarUrl={comment.author.avatarUrl}
                    online={presence.statusFor(comment.author.id)}
                    size={isReply ? 28 : 32}
                  />
                  <div className="comment-content-wrap">
                    <div className="comment-bubble">
                      <div className="comment-meta-row">
                        <strong>{comment.author.displayName}</strong>
                        <small>
                          <time dateTime={comment.createdAt}>
                            {formatRelativeTime(comment.createdAt, intlLocale) ?? t("community.post.justNow")}
                          </time>
                        </small>
                      </div>
                      {editingId === comment.id ? (
                        <form
                          className="comment-edit-form"
                          onSubmit={(event) => {
                            event.preventDefault();
                            void handleUpdate(comment.id);
                          }}
                        >
                          <EmojiTextField
                            value={editDraft}
                            onChange={setEditDraft}
                            maxLength={1000}
                            aria-label={t("community.comments.edit")}
                            autoFocus
                            multiline
                            rows={3}
                          />
                          <div className="comment-edit-actions">
                            <button type="button" onClick={() => setEditingId(null)}>
                              <X size={14} aria-hidden="true" /> {t("community.comments.cancelEdit")}
                            </button>
                            <button type="submit" disabled={!editDraft.trim() || savingEdit}>
                              <Check size={14} aria-hidden="true" />{" "}
                              {savingEdit ? t("community.comments.saving") : t("community.comments.save")}
                            </button>
                          </div>
                        </form>
                      ) : (
                        <p>{comment.content}</p>
                      )}
                    </div>
                    <div className="comment-actions">
                      <button
                        type="button"
                        className={comment.likedByMe ? "is-liked" : ""}
                        onClick={() => void toggleReaction(comment)}
                        aria-pressed={comment.likedByMe}
                      >
                        {comment.likeCount ? <span>{comment.likeCount}</span> : null}
                        <ThumbsUp size={14} aria-hidden="true" /> {t("community.comments.like")}
                      </button>
                      {!isReply ? (
                        <button
                          type="button"
                          onClick={() => {
                            setReplyingTo(replyingTo === root.id ? null : root.id);
                            setReplyDraft("");
                          }}
                        >
                          <MessageCircle size={14} aria-hidden="true" /> {t("community.comments.reply")}
                        </button>
                      ) : null}
                      {comment.eyesCount > 0 ? (
                        <span className="comment-eyes-count" title={t("community.comments.readByAi")}>
                          <Eye size={14} aria-hidden="true" /> {comment.eyesCount}
                        </span>
                      ) : null}
                      {user && (user.id === comment.author.id || user.role === "admin") ? (
                        <div className="comment-menu-wrap">
                          <button
                            type="button"
                            className="comment-menu-trigger"
                            aria-label={t("community.comments.moreActions")}
                            aria-expanded={openMenuId === comment.id}
                            onClick={() => setOpenMenuId(openMenuId === comment.id ? null : comment.id)}
                          >
                            <MoreHorizontal size={17} aria-hidden="true" />
                          </button>
                          {openMenuId === comment.id ? (
                            <div className="comment-menu">
                              <button
                                type="button"
                                onClick={() => {
                                  setEditDraft(comment.content);
                                  setEditingId(comment.id);
                                  setOpenMenuId(null);
                                }}
                              >
                                <Pencil size={14} aria-hidden="true" /> {t("community.comments.edit")}
                              </button>
                              <button type="button" onClick={() => void handleDelete(comment)}>
                                <Trash2 size={14} aria-hidden="true" /> {t("community.comments.delete")}
                              </button>
                            </div>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                    {!isReply && replyingTo === root.id && user ? (
                      <form
                        className="comment-reply-form"
                        onSubmit={(event) => void handleSubmit(event, root.id)}
                      >
                        <EmojiTextField
                          value={replyDraft}
                          onChange={setReplyDraft}
                          placeholder={t("community.comments.replyPlaceholder")}
                          maxLength={1000}
                          aria-label={t("community.comments.replyPlaceholder")}
                          multiline
                          rows={1}
                          autoResize
                          onKeyDown={submitOnEnter}
                        />
                        <Button type="submit" icon={Send} size="sm" loading={sending} disabled={!replyDraft.trim()}>
                          {t("community.comments.send")}
                        </Button>
                      </form>
                    ) : null}
                  </div>
                </li>
              );
              return (
                <li key={root.id} className="comment-thread">
                  <ul className="comment-list comment-thread-root" role="list">
                    {renderComment(root, false)}
                  </ul>
                  {thread.length ? (
                    <ul className="comment-list comment-replies" role="list">
                      {thread.map((comment) => renderComment(comment, true))}
                    </ul>
                  ) : null}
                </li>
              );
            })}
        </ul>
      ) : null}
      {error ? <p className="form-error">{error}</p> : null}
      {user ? (
        <form className="comment-form" onSubmit={handleSubmit}>
          <EmojiTextField
            value={draft}
            onChange={setDraft}
            placeholder={t("community.comments.placeholder")}
            maxLength={1000}
            aria-label={t("community.comments.placeholder")}
            multiline
            rows={1}
            autoResize
            onKeyDown={submitOnEnter}
          />
          <Button type="submit" icon={Send} size="sm" loading={sending} disabled={!draft.trim()}>
            {t("community.comments.send")}
          </Button>
        </form>
      ) : (
        <p className="muted comment-login-note">
          <Link href={`/login?next=${encodeURIComponent(loginNext)}`}>{t("community.comments.loginToComment")}</Link>
        </p>
      )}
    </div>
  );
}
