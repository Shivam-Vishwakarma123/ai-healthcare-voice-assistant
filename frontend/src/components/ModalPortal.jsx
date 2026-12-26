import { useEffect } from "react";
import { createPortal } from "react-dom";

let activeModalLocks = 0;
let savedBodyOverflow = "";

function lockBodyScroll() {
  if (typeof document === "undefined") return;
  if (activeModalLocks === 0) {
    savedBodyOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
  }
  activeModalLocks += 1;
}

function unlockBodyScroll() {
  if (typeof document === "undefined") return;
  activeModalLocks = Math.max(0, activeModalLocks - 1);
  if (activeModalLocks === 0) {
    document.body.style.overflow = savedBodyOverflow;
  }
}

// Mounts modal/dialog overlays directly into document.body with ref-counted scroll locking,
// preventing containing-block traps inside scrolled or animated workspace containers.
export default function ModalPortal({ children, lockScroll = true }) {
  useEffect(() => {
    if (!lockScroll) return undefined;
    lockBodyScroll();
    return () => {
      unlockBodyScroll();
    };
  }, [lockScroll]);

  if (typeof document === "undefined") return null;
  return createPortal(children, document.body);
}
