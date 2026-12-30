const API_BASE = (import.meta.env?.VITE_API_BASE_URL || "http://localhost:8000/api/v1").replace(/\/+$/, "");

// Normalizes request headers into an object preserving Title-Case casing conventions for HTTP headers.
function normalizeHeaders(headers) {
  if (!headers) return {};
  // Headers normalizes names to lowercase; restore conventional casing so callers
  // that inspect the fetch options (and the existing Idempotency-Key contract)
  // see the same key they supplied. HTTP itself treats header names case-insensitively.
  if (headers instanceof Headers) {
    return Object.fromEntries(
      [...headers.entries()].map(([name, value]) => [
        name.split("-").map((part) => part ? `${part[0].toUpperCase()}${part.slice(1)}` : part).join("-"),
        value,
      ]),
    );
  }
  if (Array.isArray(headers)) return Object.fromEntries(headers);
  if (typeof headers === "object") return { ...headers };
  return {};
}

// Dispatches authenticated HTTP requests to CareVoice backend with error unwrapping and CORS diagnostics.
export async function apiRequest(path, token, options = {}) {
  const isMultipart = typeof FormData !== "undefined" && options.body instanceof FormData;
  const headers = {
    ...(options.body && !isMultipart ? { "Content-Type": "application/json" } : {}),
    ...normalizeHeaders(options.headers),
  };
  if (token) headers.Authorization = `Bearer ${token}`;

  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  let response;
  try {
    response = await fetch(`${API_BASE}${normalizedPath}`, { ...options, headers });
  } catch (error) {
    if (error?.name === "AbortError") throw error;
    if (error instanceof TypeError) {
      throw new Error("Could not reach the CareVoice API. Check that the backend is running and that its CORS settings allow this page.");
    }
    throw error;
  }
  let data = null;
  if (response.status !== 204) {
    try {
      data = await response.json();
    } catch {
      if (response.ok) throw new Error("Server returned an invalid response.");
    }
  }
  if (!response.ok) {
    if (response.status === 401 && token && typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
      window.dispatchEvent(new CustomEvent("carevoice:unauthorized"));
    }
    const detail = data?.detail;
    const message = typeof detail === "string"
      ? detail
      : typeof detail?.message === "string"
        ? detail.message
        : `Request failed (${response.status})`;
    const error = new Error(message);
    error.status = response.status;
    error.detail = detail;
    if (response.headers.get("x-2fa-required") === "true") {
      error.twoFactorRequired = true;
    }
    if (detail && typeof detail === "object") {
      error.providerHttpStatus = Number.isInteger(detail.provider_http_status) ? detail.provider_http_status : undefined;
      error.providerCode = typeof detail.provider_code === "string" ? detail.provider_code : undefined;
      error.providerReason = typeof detail.provider_reason === "string" ? detail.provider_reason : undefined;
      error.providerField = typeof detail.provider_field === "string" ? detail.provider_field : undefined;
    }
    throw error;
  }
  return data;
}

// Downloads authenticated binary files (e.g. PDF receipts) through the centralized API helper.
export async function apiDownloadBlob(path, token, options = {}) {
  const headers = {
    ...normalizeHeaders(options.headers),
  };
  if (token) headers.Authorization = `Bearer ${token}`;

  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  let response;
  try {
    response = await fetch(`${API_BASE}${normalizedPath}`, { ...options, headers });
  } catch (error) {
    if (error?.name === "AbortError") throw error;
    if (error instanceof TypeError) {
      throw new Error("Could not reach the CareVoice API. Check that the backend is running and that its CORS settings allow this page.");
    }
    throw error;
  }
  if (!response.ok) {
    if (response.status === 401 && token && typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
      window.dispatchEvent(new CustomEvent("carevoice:unauthorized"));
    }
    let detailMessage = `Request failed (${response.status})`;
    try {
      const payload = await response.json();
      if (typeof payload?.detail === "string") detailMessage = payload.detail;
      else if (typeof payload?.detail?.message === "string") detailMessage = payload.detail.message;
    } catch {
      // Keep HTTP status fallback
    }
    const error = new Error(detailMessage);
    error.status = response.status;
    throw error;
  }
  const blob = await response.blob();
  const contentDisposition = response.headers.get("content-disposition") || "";
  const match = /filename="([^"]+)"/i.exec(contentDisposition);
  return {
    blob,
    filename: match?.[1] || "",
    contentType: response.headers.get("content-type") || blob.type || "application/octet-stream",
  };
}

// Opens an authenticated Server-Sent Events (SSE) stream via Authorization header (never URL query tokens).
export async function openEventStream(path, token, options = {}) {
  const headers = {
    Accept: "text/event-stream",
    ...normalizeHeaders(options.headers),
  };
  if (token) headers.Authorization = `Bearer ${token}`;

  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return fetch(`${API_BASE}${normalizedPath}`, {
    method: "GET",
    headers,
    signal: options.signal,
    cache: "no-store",
  });
}

// Safely parses stored user profile data from localStorage with corrupted JSON fallback cleanup.
export function readCachedUser() {
  try {
    const value = localStorage.getItem("ahva_user");
    return value ? JSON.parse(value) : null;
  } catch {
    try {
      localStorage.removeItem("ahva_user");
    } catch {
      return null;
    }
    return null;
  }
}

// Formats minor currency units (paise/cents) into localized currency strings with standard symbol formatting.
export function formatMoney(amountMinor, currency = "INR") {
  return new Intl.NumberFormat("en-IN", { style: "currency", currency }).format(amountMinor / 100);
}
