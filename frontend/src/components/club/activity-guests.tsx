"use client";

import { useI18n } from "@/i18n/i18n-provider";

export function ActivityGuests({ value, onChange, disabled = false }: {
  value: number;
  onChange: (value: number) => void;
  disabled?: boolean;
}) {
  const { t } = useI18n();
  return (
    <fieldset className="activity-guests" disabled={disabled}>
      <legend>{t("club.detail.join.guests")}</legend>
      <div className="activity-guests-options">
        {[0, 1, 2, 3, 4, 5].map((count) => (
          <button
            key={count}
            type="button"
            className={count === value ? "is-selected" : undefined}
            aria-pressed={count === value}
            aria-label={t("club.detail.join.guestOption", { count })}
            onClick={() => onChange(count)}
          >
            +{count}
          </button>
        ))}
      </div>
    </fieldset>
  );
}
