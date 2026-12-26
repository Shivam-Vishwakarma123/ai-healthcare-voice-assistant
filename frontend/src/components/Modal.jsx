import { useEffect, useId, useRef } from "react";
import ModalPortal from "./ModalPortal";

// Accessible modal dialog primitive rendered in document.body with focus trap and clean internal scrolling.
export default function Modal({
  isOpen,
  onClose,
  title,
  children,
  footer = null,
  size = "medium",
  language = "en",
  className = "",
  bodyClassName = "",
}) {
  const dialogRef = useRef(null);
  const bodyRef = useRef(null);
  const titleId = useId();
  const hi = language === "hi";

  useEffect(() => {
    if (!isOpen) return undefined;

    const previouslyFocused = document.activeElement;
    if (bodyRef.current) bodyRef.current.scrollTop = 0;
    const focusTarget = dialogRef.current?.querySelector(
      "button, input, select, textarea, [href], [tabindex]:not([tabindex='-1'])"
    );
    focusTarget?.focus?.({ preventScroll: true });

    function handleKeyDown(event) {
      if (event.key === "Escape") {
        onClose();
        return;
      }

      if (event.key === "Tab" && dialogRef.current) {
        const focusableElements = [
          ...dialogRef.current.querySelectorAll(
            "button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [href], [tabindex]:not([tabindex='-1'])"
          ),
        ];
        const firstElement = focusableElements[0];
        const lastElement = focusableElements[focusableElements.length - 1];

        if (event.shiftKey && document.activeElement === firstElement) {
          event.preventDefault();
          lastElement?.focus?.({ preventScroll: true });
        } else if (!event.shiftKey && document.activeElement === lastElement) {
          event.preventDefault();
          firstElement?.focus?.({ preventScroll: true });
        }
      }
    }

    window.addEventListener("keydown", handleKeyDown);

    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      previouslyFocused?.focus?.({ preventScroll: true });
    };
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  return (
    <ModalPortal>
      <div
        className="cv-modal-backdrop"
        role="presentation"
        onMouseDown={(event) => {
          if (event.target === event.currentTarget) {
            onClose();
          }
        }}
      >
        <div
          ref={dialogRef}
          className={`cv-modal cv-modal-${size} ${className}`.trim()}
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
        >
          <div className="cv-modal-header">
            <h2 id={titleId}>{title}</h2>
            <button
              className="cv-modal-close"
              type="button"
              onClick={onClose}
              aria-label={hi ? "बंद करें" : "Close"}
            >
              ×
            </button>
          </div>
          <div ref={bodyRef} className={`cv-modal-body ${bodyClassName}`.trim()}>
            {children}
          </div>
          {footer && <div className="cv-modal-footer">{footer}</div>}
        </div>
      </div>
    </ModalPortal>
  );
}
