// The bridge's /admin/api, called with the token the user signed in with.
import { toast } from "./ui.js";

export class SignedOut extends Error {}

let token = null;
let refused = () => {};

export const setToken = (value) => { token = value; };
// handler runs when the bridge turns the token down, before the request throws SignedOut.
export const onRefused = (handler) => { refused = handler; };

async function send(path, { method = "GET", body, etag } = {}) {
  const headers = { Authorization: `Bearer ${token}` };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (etag) headers["If-Match"] = etag;
  let response;
  try {
    response = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new Error("The bridge isn't reachable. Is it still running?");
  }
  if (response.status === 401) {
    refused();
    throw new SignedOut();
  }
  return response;
}

export async function api(path, options = {}) {
  const response = await send(path, options);
  const data = await response.json().catch(() => ({}));
  return { status: response.status, ok: response.ok, data, etag: response.headers.get("ETag") };
}

export async function postBlob(path, body) {
  const response = await send(path, { method: "POST", body });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(data.error || `HTTP ${response.status}`);
  }
  return response.blob();
}

export async function get(path) {
  const { ok, status, data } = await api(path);
  if (!ok) throw new Error(data.error || `HTTP ${status}`);
  return data;
}

export function failed(error) {
  if (!(error instanceof SignedOut)) toast(error.message);
}
