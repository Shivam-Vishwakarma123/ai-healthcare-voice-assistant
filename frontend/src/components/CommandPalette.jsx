import { useEffect, useMemo, useRef, useState } from "react";
import { getNavigationForRole } from "../services/roleAccess";
import CareIcon from "./CareIcons";
import { NavIcon } from "./NavIcons";
import ModalPortal from "./ModalPortal";

export default function CommandPalette({
  isOpen,
  onClose,
  user,
  language = "en",
  theme = "system",
  onNavigate,
  onChangeTheme,
  onChangeLanguage,
}) {
  const hi = language === "hi";
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef(null);
  const dialogRef = useRef(null);

  const items = useMemo(() => {
    const navItems = getNavigationForRole(user?.role).map((nav) => ({
      id: `nav:${nav.id}`,
      group: hi ? "कार्यक्षेत्र" : "Workspaces",
      label: hi ? nav.hi : nav.en,
      keywords: `${nav.id} ${nav.en} ${nav.hi}`.toLowerCase(),
      iconType: "nav",
      icon: nav.id,
      action: () => onNavigate?.(nav.id),
    }));

    const quickActions = [
      {
        id: "theme:light",
        group: hi ? "त्वरित क्रियाएँ" : "Quick Actions",
        label: hi ? "लाइट थीम चालू करें" : "Switch to Light theme",
        keywords: "theme light bright mode थीम लाइट",
        iconType: "care",
        icon: "sun",
        badge: theme === "light" ? (hi ? "सक्रिय" : "Active") : "",
        action: () => onChangeTheme?.("light"),
      },
      {
        id: "theme:dark",
        group: hi ? "त्वरित क्रियाएँ" : "Quick Actions",
        label: hi ? "डार्क थीम चालू करें" : "Switch to Dark theme",
        keywords: "theme dark night mode थीम डार्क",
        iconType: "care",
        icon: "moon",
        badge: theme === "dark" ? (hi ? "सक्रिय" : "Active") : "",
        action: () => onChangeTheme?.("dark"),
      },
      {
        id: "lang:toggle",
        group: hi ? "त्वरित क्रियाएँ" : "Quick Actions",
        label: hi ? "Switch language to English (EN)" : "भाषा हिंदी में बदलें (HI)",
        keywords: "language hindi english en hi भाषा हिंदी अंग्रेजी",
        iconType: "care",
        icon: "globe",
        action: () => onChangeLanguage?.(hi ? "en" : "hi"),
      },
    ];

    return [...navItems, ...quickActions];
  }, [user?.role, hi, theme, onNavigate, onChangeTheme, onChangeLanguage]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter((item) => item.label.toLowerCase().includes(q) || item.keywords.includes(q));
  }, [items, query]);

  useEffect(() => {
    if (!isOpen) return undefined;
    const previouslyFocused = document.activeElement;
    setQuery("");
    setActiveIndex(0);
    const t = window.setTimeout(() => inputRef.current?.focus(), 20);
    return () => {
      window.clearTimeout(t);
      previouslyFocused?.focus?.({ preventScroll: true });
    };
  }, [isOpen]);

  useEffect(() => {
    if (activeIndex >= filtered.length) {
      setActiveIndex(0);
    }
  }, [filtered.length, activeIndex]);

  useEffect(() => {
    if (!isOpen) return undefined;
    const onKeyDown = (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose?.();
      } else if (event.key === "ArrowDown") {
        event.preventDefault();
        setActiveIndex((prev) => (filtered.length ? (prev + 1) % filtered.length : 0));
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        setActiveIndex((prev) => (filtered.length ? (prev - 1 + filtered.length) % filtered.length : 0));
      } else if (event.key === "Tab" && dialogRef.current) {
        const focusables = [
          ...dialogRef.current.querySelectorAll(
            "button:not(:disabled), input:not(:disabled), [href], [tabindex]:not([tabindex='-1'])"
          ),
        ];
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus?.({ preventScroll: true });
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus?.({ preventScroll: true });
        }
      } else if (event.key === "Enter" && filtered[activeIndex]) {
        event.preventDefault();
        filtered[activeIndex].action();
        onClose?.();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isOpen, filtered, activeIndex, onClose]);

  if (!isOpen) return null;

  return (
    <ModalPortal>
      <div
        className="cv-cmdk-backdrop"
        role="presentation"
        onMouseDown={(e) => {
          if (e.target === e.currentTarget) onClose?.();
        }}
      >
        <div
          ref={dialogRef}
          className="cv-cmdk-dialog"
          role="dialog"
          aria-modal="true"
          aria-label={hi ? "त्वरित कमांड पैलेट" : "Quick command palette"}
        >
          <div className="cv-cmdk-search-row">
            <CareIcon name="search" size={17} />
            <input
              ref={inputRef}
              type="text"
              className="cv-cmdk-input"
              value={query}
              onChange={(e) => { setQuery(e.target.value); setActiveIndex(0); }}
              placeholder={hi ? "कार्यक्षेत्र, थीम या भाषा खोजें…" : "Jump to workspace, switch theme or language…"}
              aria-label={hi ? "कमांड खोजें" : "Search commands"}
            />
            <kbd className="cv-cmdk-kbd">Esc</kbd>
          </div>

          <div className="cv-cmdk-results" role="listbox">
            {filtered.length === 0 ? (
              <div className="cv-cmdk-empty">
                {hi ? "कोई मिलान कमांड नहीं मिला।" : "No matching workspaces or actions."}
              </div>
            ) : (
              filtered.map((item, idx) => (
                <button
                  key={item.id}
                  type="button"
                  role="option"
                  aria-selected={idx === activeIndex}
                  className={`cv-cmdk-item ${idx === activeIndex ? "is-active" : ""}`}
                  onMouseEnter={() => setActiveIndex(idx)}
                  onClick={() => {
                    item.action();
                    onClose?.();
                  }}
                >
                  <span className="cv-cmdk-item-icon" aria-hidden="true">
                    {item.iconType === "nav" ? <NavIcon name={item.icon} /> : <CareIcon name={item.icon} size={17} />}
                  </span>
                  <span className="cv-cmdk-item-copy">
                    <strong>{item.label}</strong>
                    <small>{item.group}</small>
                  </span>
                  {item.badge && <span className="cv-badge cv-badge-success">{item.badge}</span>}
                </button>
              ))
            )}
          </div>

          <div className="cv-cmdk-footer">
            <span><kbd>↑</kbd> <kbd>↓</kbd> {hi ? "चुनें" : "navigate"}</span>
            <span><kbd>↵</kbd> {hi ? "खोलें" : "open"}</span>
            <span>{hi ? `भूमिका: ${user?.role || ""}` : `Role: ${user?.role || ""}`}</span>
          </div>
        </div>
      </div>
    </ModalPortal>
  );
}
