try {
  const pref = localStorage.getItem("carevoice_theme") || "system";
  const resolved = pref === "system"
    ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")
    : pref;
  document.documentElement.dataset.theme = resolved;
  document.documentElement.style.colorScheme = resolved;
} catch {
  // Ignore storage restrictions during initial theme hydration
}
