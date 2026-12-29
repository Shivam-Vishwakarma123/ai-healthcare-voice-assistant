// Browser WebAuthn / FIDO2 conversion & capability helpers.

export function isWebAuthnSupported() {
  return (
    typeof window !== "undefined" &&
    typeof window.PublicKeyCredential === "function" &&
    typeof navigator !== "undefined" &&
    Boolean(navigator.credentials?.create) &&
    Boolean(navigator.credentials?.get)
  );
}

export function isRawIpHost(hostname = typeof window !== "undefined" ? window.location?.hostname : "") {
  const host = String(hostname || "").trim().replace(/^\[|\]$/g, "");
  if (!host) return false;
  if (/^\d{1,3}(\.\d{1,3}){3}$/.test(host)) return true;
  if (host.includes(":")) return true; // IPv6 literal
  return false;
}

export function getWebAuthnEnvironmentIssue(rpId = "localhost") {
  if (typeof window === "undefined") {
    return { supported: false, reason: "ssr" };
  }
  if (!window.isSecureContext) {
    return { supported: false, reason: "insecure_context" };
  }
  if (isRawIpHost(window.location?.hostname)) {
    return { supported: false, reason: "raw_ip", expectedHost: rpId };
  }
  if (!isWebAuthnSupported()) {
    return { supported: false, reason: "unsupported_browser" };
  }
  return { supported: true, reason: null };
}

export function base64UrlToArrayBuffer(value) {
  const cleaned = String(value || "").trim().replace(/-/g, "+").replace(/_/g, "/");
  const padded = cleaned + "=".repeat((4 - (cleaned.length % 4)) % 4);
  const binary = window.atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes.buffer;
}

export function arrayBufferToBase64Url(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (let i = 0; i < bytes.byteLength; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return window.btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

export function toPublicKeyCreationOptions(options) {
  return {
    ...options,
    challenge: base64UrlToArrayBuffer(options.challenge),
    user: {
      ...options.user,
      id: base64UrlToArrayBuffer(options.user.id),
    },
    ...(Array.isArray(options.excludeCredentials)
      ? {
          excludeCredentials: options.excludeCredentials.map((cred) => ({
            ...cred,
            id: base64UrlToArrayBuffer(cred.id),
          })),
        }
      : {}),
  };
}

export function toPublicKeyRequestOptions(options) {
  return {
    ...options,
    challenge: base64UrlToArrayBuffer(options.challenge),
    ...(Array.isArray(options.allowCredentials)
      ? {
          allowCredentials: options.allowCredentials.map((cred) => ({
            ...cred,
            id: base64UrlToArrayBuffer(cred.id),
          })),
        }
      : {}),
  };
}

export function serializeRegistrationCredential(credential) {
  const transports =
    typeof credential.response?.getTransports === "function"
      ? credential.response.getTransports()
      : undefined;
  return {
    id: credential.id,
    rawId: arrayBufferToBase64Url(credential.rawId),
    type: credential.type,
    ...(credential.authenticatorAttachment ? { authenticatorAttachment: credential.authenticatorAttachment } : {}),
    response: {
      clientDataJSON: arrayBufferToBase64Url(credential.response.clientDataJSON),
      attestationObject: arrayBufferToBase64Url(credential.response.attestationObject),
      ...(transports ? { transports } : {}),
    },
  };
}

export function serializeAuthenticationCredential(credential) {
  return {
    id: credential.id,
    rawId: arrayBufferToBase64Url(credential.rawId),
    type: credential.type,
    ...(credential.authenticatorAttachment ? { authenticatorAttachment: credential.authenticatorAttachment } : {}),
    response: {
      clientDataJSON: arrayBufferToBase64Url(credential.response.clientDataJSON),
      authenticatorData: arrayBufferToBase64Url(credential.response.authenticatorData),
      signature: arrayBufferToBase64Url(credential.response.signature),
      ...(credential.response.userHandle
        ? { userHandle: arrayBufferToBase64Url(credential.response.userHandle) }
        : {}),
    },
  };
}
