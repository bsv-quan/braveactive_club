"use client";

import { Smile } from "lucide-react";
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { createPortal } from "react-dom";
import { useI18n } from "@/i18n/i18n-provider";

const EMOJIS = ["😀", "😃", "😄", "😁", "😂", "😊", "😍", "🥰", "😘", "😉", "😎", "🤔", "😢", "😭", "😡", "👍", "👏", "🙏", "❤️", "🎉", "🔥", "💪", "⚽", "🏸"];

const EMOTICONS: Array<[RegExp, string]> = [
  [/:-\)/gi, "🙂"],
  [/:\)/g, "🙂"],
  [/:-\(/g, "🙁"],
  [/:\(/g, "🙁"],
  [/:-D/gi, "😄"],
  [/:D/gi, "😄"],
  [/;-\)/g, "😉"],
  [/;\)/g, "😉"],
  [/:-P/gi, "😛"],
  [/:P/gi, "😛"],
  [/<3/g, "❤️"],
];

function parseEmoticons(value: string) {
  return EMOTICONS.reduce((text, [pattern, emoji]) => text.replace(pattern, emoji), value);
}

type Props = {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  "aria-label": string;
  maxLength: number;
  multiline?: boolean;
  rows?: number;
  className?: string;
  autoFocus?: boolean;
  autoResize?: boolean;
  onKeyDown?: (event: ReactKeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => void;
};

/** Controlled text field with an emoji picker and common emoticon conversion. */
export function EmojiTextField({
  value,
  onChange,
  placeholder,
  "aria-label": ariaLabel,
  maxLength,
  multiline = false,
  rows = 3,
  className,
  autoFocus,
  autoResize = false,
  onKeyDown,
}: Props) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [pickerPosition, setPickerPosition] = useState<{ top: number; left: number } | null>(null);
  const fieldRef = useRef<HTMLInputElement | HTMLTextAreaElement>(null);
  const pickerButtonRef = useRef<HTMLButtonElement>(null);
  const pickerPanelRef = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    if (!open) return;
    const updatePosition = () => {
      const trigger = pickerButtonRef.current;
      const panel = pickerPanelRef.current;
      if (!trigger || !panel) return;
      const triggerRect = trigger.getBoundingClientRect();
      const panelRect = panel.getBoundingClientRect();
      const viewportPadding = 8;
      const left = Math.max(
        viewportPadding,
        Math.min(
          triggerRect.right - panelRect.width,
          window.innerWidth - panelRect.width - viewportPadding,
        ),
      );
      const below = triggerRect.bottom + viewportPadding;
      const above = triggerRect.top - panelRect.height - viewportPadding;
      const top =
        below + panelRect.height <= window.innerHeight - viewportPadding
          ? below
          : above >= viewportPadding
            ? above
            : Math.max(
                viewportPadding,
                Math.min(below, window.innerHeight - panelRect.height - viewportPadding),
              );
      setPickerPosition({ top, left });
    };

    updatePosition();
    window.addEventListener("resize", updatePosition);
    window.addEventListener("scroll", updatePosition, true);
    return () => {
      window.removeEventListener("resize", updatePosition);
      window.removeEventListener("scroll", updatePosition, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const closeOnOutsidePointer = (event: PointerEvent) => {
      const target = event.target;
      if (
        target instanceof Node &&
        !pickerPanelRef.current?.contains(target) &&
        !pickerButtonRef.current?.contains(target)
      ) {
        setOpen(false);
      }
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        pickerButtonRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", closeOnOutsidePointer);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutsidePointer);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [open]);

  useEffect(() => {
    if (!multiline || !autoResize) return;
    const field = fieldRef.current;
    if (!(field instanceof HTMLTextAreaElement)) return;

    const resizeField = () => {
      field.style.height = "auto";
      field.style.height = `${field.scrollHeight}px`;
    };
    resizeField();
    const observer = new ResizeObserver(resizeField);
    observer.observe(field.parentElement ?? field);
    return () => observer.disconnect();
  }, [autoResize, multiline, value]);

  function updateValue(field: HTMLInputElement | HTMLTextAreaElement) {
    const cursor = field.selectionStart ?? field.value.length;
    const parsed = parseEmoticons(field.value);
    onChange(parsed);
    const nextCursor = parseEmoticons(field.value.slice(0, cursor)).length;
    requestAnimationFrame(() => fieldRef.current?.setSelectionRange(nextCursor, nextCursor));
  }

  function insertEmoji(emoji: string) {
    const field = fieldRef.current;
    if (!field) return;
    const start = field.selectionStart ?? value.length;
    const end = field.selectionEnd ?? start;
    const next = `${value.slice(0, start)}${emoji}${value.slice(end)}`;
    onChange(next);
    setOpen(false);
    requestAnimationFrame(() => {
      fieldRef.current?.focus();
      const cursor = start + emoji.length;
      fieldRef.current?.setSelectionRange(cursor, cursor);
    });
  }

  const fieldClassName = ["emoji-text-field", className].filter(Boolean).join(" ");

  return (
    <div className={`emoji-field-wrap${multiline ? " emoji-field-multiline" : ""}`}>
      {multiline ? (
        <textarea
          ref={(element) => { fieldRef.current = element; }}
          className={fieldClassName}
          value={value}
          onChange={(event) => updateValue(event.currentTarget)}
          placeholder={placeholder}
          maxLength={maxLength}
          rows={rows}
          aria-label={ariaLabel}
          autoFocus={autoFocus}
          onKeyDown={onKeyDown}
          style={autoResize ? { overflow: "hidden", resize: "none" } : undefined}
        />
      ) : (
        <input
          ref={(element) => { fieldRef.current = element; }}
          className={fieldClassName}
          value={value}
          onChange={(event) => updateValue(event.currentTarget)}
          placeholder={placeholder}
          maxLength={maxLength}
          aria-label={ariaLabel}
          autoFocus={autoFocus}
          onKeyDown={onKeyDown}
        />
      )}
      <button
        ref={pickerButtonRef}
        className="emoji-picker-trigger"
        type="button"
        aria-label={t("common.emojiPicker")}
        aria-expanded={open}
        title={t("common.emojiPicker")}
        onClick={() =>
          setOpen((current) => {
            if (!current) setPickerPosition(null);
            return !current;
          })
        }
      >
        <Smile size={19} aria-hidden />
      </button>
      {open && typeof document !== "undefined"
        ? createPortal(
            <div
              ref={pickerPanelRef}
              className="emoji-picker-panel"
              role="group"
              aria-label={t("common.emojiPicker")}
              style={{
                top: pickerPosition?.top ?? 0,
                left: pickerPosition?.left ?? 0,
                visibility: pickerPosition ? "visible" : "hidden",
              }}
            >
              {EMOJIS.map((emoji) => (
                <button
                  key={emoji}
                  type="button"
                  aria-label={t("common.chooseEmoji", { emoji })}
                  onClick={() => insertEmoji(emoji)}
                >
                  {emoji}
                </button>
              ))}
              <button
                type="button"
                className="emoji-picker-dismiss"
                onClick={() => {
                  setOpen(false);
                  pickerButtonRef.current?.focus();
                }}
              >
                {t("common.cancel")}
              </button>
            </div>,
            pickerButtonRef.current?.closest("dialog") ?? document.body,
          )
        : null}
    </div>
  );
}
