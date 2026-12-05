// C02 / ADR-042 D1: WebAuthn JSON <-> browser objects. The server (py_webauthn) speaks the W3C WebAuthn L3 JSON forms;
// modern browsers parse and serialise them natively, older ones get the equivalent base64url conversion below.

export function base64urlToBuffer(value) {
  const base64 = String(value).replace(/-/g, "+").replace(/_/g, "/");
  const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes.buffer;
}

export function bufferToBase64url(buffer) {
  const bytes = buffer instanceof ArrayBuffer ? new Uint8Array(buffer) : new Uint8Array(buffer.buffer, buffer.byteOffset, buffer.byteLength);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

const descriptor = (item) => ({ ...item, id: base64urlToBuffer(item.id) });

export function creationOptionsFromJSON(json, PublicKeyCredentialRef = globalThis.PublicKeyCredential) {
  if (typeof PublicKeyCredentialRef?.parseCreationOptionsFromJSON === "function") return PublicKeyCredentialRef.parseCreationOptionsFromJSON(json);
  return {
    ...json,
    challenge: base64urlToBuffer(json.challenge),
    user: { ...json.user, id: base64urlToBuffer(json.user.id) },
    excludeCredentials: (json.excludeCredentials || []).map(descriptor),
  };
}

export function requestOptionsFromJSON(json, PublicKeyCredentialRef = globalThis.PublicKeyCredential) {
  if (typeof PublicKeyCredentialRef?.parseRequestOptionsFromJSON === "function") return PublicKeyCredentialRef.parseRequestOptionsFromJSON(json);
  return { ...json, challenge: base64urlToBuffer(json.challenge), allowCredentials: (json.allowCredentials || []).map(descriptor) };
}

export function credentialToJSON(credential) {
  if (typeof credential?.toJSON === "function") return credential.toJSON();
  const response = credential.response;
  const encoded = { clientDataJSON: bufferToBase64url(response.clientDataJSON) };
  if (response.attestationObject) {
    encoded.attestationObject = bufferToBase64url(response.attestationObject);
    encoded.transports = typeof response.getTransports === "function" ? response.getTransports() : [];
  } else {
    encoded.authenticatorData = bufferToBase64url(response.authenticatorData);
    encoded.signature = bufferToBase64url(response.signature);
    encoded.userHandle = response.userHandle ? bufferToBase64url(response.userHandle) : null;
  }
  return {
    id: credential.id,
    rawId: bufferToBase64url(credential.rawId),
    type: credential.type,
    response: encoded,
    clientExtensionResults: typeof credential.getClientExtensionResults === "function" ? credential.getClientExtensionResults() : {},
    authenticatorAttachment: credential.authenticatorAttachment ?? null,
  };
}

// An IP address can never be a WebAuthn RP ID, so a page served from an IP origin cannot run a ceremony at all.
const IP_HOST = /^(\d{1,3}(\.\d{1,3}){3}|\[[0-9a-f:.]+\]|[0-9a-f]*:[0-9a-f:.]+)$/i;

// A passkey ceremony needs a secure context (https or localhost), a domain-name host and the WebAuthn API; nothing is
// offered otherwise (a control that can only fail is never shown).
export function webauthnSupported(win = globalThis) {
  const hostname = win?.location?.hostname || "";
  return Boolean(win?.isSecureContext && win?.PublicKeyCredential && win?.navigator?.credentials?.create && win?.navigator?.credentials?.get)
    && !IP_HOST.test(hostname);
}

export async function createPasskey(publicKey, { win = globalThis, signal } = {}) {
  const credential = await win.navigator.credentials.create({ publicKey: creationOptionsFromJSON(publicKey, win.PublicKeyCredential), signal });
  return credentialToJSON(credential);
}

export async function usePasskey(publicKey, { win = globalThis, signal } = {}) {
  const credential = await win.navigator.credentials.get({ publicKey: requestOptionsFromJSON(publicKey, win.PublicKeyCredential), signal });
  return credentialToJSON(credential);
}
