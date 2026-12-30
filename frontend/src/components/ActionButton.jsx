import { InlineSpinner } from "./Loaders";
import CareIcon from "./CareIcons";

/**
 * Shared accessible CareVoice action button enforcing WCAG 2.2 AA contrast,
 * single-line alignment, >= 40px touch target, and locked loading/completed geometry.
 */
export default function ActionButton({
  variant = "primary",
  loading = false,
  completed = false,
  completedLabel,
  icon,
  disabled = false,
  type = "button",
  className = "",
  children,
  ...rest
}) {
  const isDisabled = disabled || loading || completed;
  const variantClass =
    variant === "danger"
      ? "cv-btn cv-btn-danger"
      : variant === "quiet"
        ? "cv-button cv-button-quiet"
        : completed
          ? "cv-doctor-book-btn is-completed"
          : "cv-doctor-book-btn";

  return (
    <button
      type={type}
      className={`${variantClass} ${className}`.trim()}
      disabled={isDisabled}
      {...rest}
    >
      {loading && <InlineSpinner />}
      {!loading && completed && <CareIcon name="check" size={13} />}
      {!loading && !completed && icon && <CareIcon name={icon} size={13} />}
      <span>{completed && completedLabel ? completedLabel : children}</span>
    </button>
  );
}
