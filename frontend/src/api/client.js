import { supabase } from "../lib/supabaseClient";

const TOKEN_KEY = "proofcheck_access_token";

export function getStoredToken() {
  return localStorage.getItem(TOKEN_KEY);
}

export function setStoredToken(token) {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

export async function getAuthToken() {
  try {
    const { data } = await supabase.auth.getSession();
    const sessionToken = data?.session?.access_token;
    if (sessionToken) {
      return sessionToken;
    }
  } catch {
    // Fallback to stored token if session lookup fails
  }
  return getStoredToken();
}

export async function apiRequest(path, options = {}) {
  const token = await getAuthToken();
  const headers = {
    ...(options.headers || {}),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }

  const response = await fetch(path, {
    ...options,
    headers,
  });

  if (response.status === 204) {
    return null;
  }

  let data = null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    data = await response.json();
  } else {
    data = await response.text();
  }

  if (!response.ok) {
    let message =
      response.status >= 500 && (!data || (typeof data === "string" && !data.trim()))
        ? "Unable to reach the ProofCheck backend server. Please verify the backend service is running."
        : `Request failed (${response.status})`;
    if (data && typeof data === "object") {
      if (typeof data.detail === "string") {
        message = data.detail;
      } else if (Array.isArray(data.detail)) {
        message = data.detail
          .map((item) => {
            const loc = Array.isArray(item.loc)
              ? item.loc.filter((p) => p !== "body").join(".")
              : "";
            return loc ? `${loc}: ${item.msg}` : item.msg;
          })
          .filter(Boolean)
          .join(" ");
      } else if (typeof data.message === "string") {
        message = data.message;
      }
    } else if (typeof data === "string" && data) {
      message = data;
    }
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }

  return data;
}

export async function uploadWithProgress(path, formData, onProgress) {
  const token = await getAuthToken();
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", path, true);

    if (token) {
      xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    }

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && typeof onProgress === "function") {
        const percent = Math.round((event.loaded / event.total) * 100);
        onProgress(percent);
      }
    };

    xhr.onload = () => {
      let parsed = null;
      try {
        parsed = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch {
        parsed = xhr.responseText;
      }

      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(parsed);
      } else {
        const message =
          (parsed && typeof parsed === "object" && (parsed.detail || parsed.message)) ||
          `Upload failed (${xhr.status})`;
        const err = new Error(message);
        err.status = xhr.status;
        reject(err);
      }
    };

    xhr.onerror = () => {
      reject(new Error("Network error while uploading document."));
    };

    xhr.send(formData);
  });
}

export async function fetchAuthenticatedBlobUrl(path) {
  const token = await getAuthToken();
  const res = await fetch(path, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok) {
    throw new Error(`Failed to load protected document image (${res.status})`);
  }
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}
