const API_BASE = (import.meta.env?.VITE_API_BASE_URL || "http://localhost:8000/api/v1").replace(/\/+$/, "");

const _inflightGets = new Map();
const _swrCache = new Map();
const _SWR_TTL_MS = 20_000;

function readCsrfCookie() {
  if (typeof document === "undefined" || !document.cookie) return "";
  const match = /(?:^|;\s*)cv_csrf=([^;]+)/.exec(document.cookie);
  return match ? decodeURIComponent(match[1]) : "";
}

function invalidateSwrCache() {
  _swrCache.clear();
}

export function clearClientApiCache() {
  _inflightGets.clear();
  _swrCache.clear();
}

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

// Dispatches authenticated HTTP requests to CareVoice backend with CSRF forwarding, GET dedup, and error unwrapping.
export async function apiRequest(path, token, options = {}) {
  const method = String(options.method || "GET").toUpperCase();
  const isMultipart = typeof FormData !== "undefined" && options.body instanceof FormData;
  const headers = {
    ...(options.body && !isMultipart ? { "Content-Type": "application/json" } : {}),
    ...normalizeHeaders(options.headers),
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = readCsrfCookie();
    if (csrf && !headers["X-CSRF-Token"]) headers["X-CSRF-Token"] = csrf;
  }

  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const dedupKey = method === "GET" && !options.signal && !options.skipDedup
    ? `${token ? token.slice(-12) : "anon"}:${normalizedPath}`
    : null;
  if (dedupKey && options.useSwr) {
    const cached = _swrCache.get(dedupKey);
    if (cached && cached.expiresAt > Date.now()) {
      return cached.data;
    }
  }
  if (dedupKey && _inflightGets.has(dedupKey)) {
    return _inflightGets.get(dedupKey);
  }

  const execute = async () => {
    let response;
    try {
      response = await fetch(`${API_BASE}${normalizedPath}`, {
        credentials: "include",
        ...options,
        headers,
      });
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
    if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
      invalidateSwrCache();
    } else if (dedupKey) {
      _swrCache.set(dedupKey, { data, expiresAt: Date.now() + _SWR_TTL_MS });
      if (_swrCache.size > 120) {
        const oldestKey = _swrCache.keys().next().value;
        _swrCache.delete(oldestKey);
      }
    }
    return data;
  };

  if (!dedupKey) return execute();
  const promise = execute().finally(() => {
    _inflightGets.delete(dedupKey);
  });
  _inflightGets.set(dedupKey, promise);
  return promise;
}

// Opens an unbuffered POST SSE stream for AI assistant chat responses (token-by-token + Stage-0 instant bypass).
export async function openAssistantStream(payload, token, options = {}) {
  const headers = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
    ...normalizeHeaders(options.headers),
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  const csrf = readCsrfCookie();
  if (csrf && !headers["X-CSRF-Token"]) headers["X-CSRF-Token"] = csrf;
  return fetch(`${API_BASE}/assistant/chat/stream`, {
    method: "POST",
    credentials: "include",
    headers,
    body: JSON.stringify(payload),
    signal: options.signal,
    cache: "no-store",
  });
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

import { formatMinorUnits } from "../utils/currency.js";

// Formats minor currency units using ISO 4217 exponents (0, 2, or 3 — never hardcodes / 100).
export function formatMoney(amountMinor, currency = "INR") {
  return formatMinorUnits(amountMinor, currency);
}
