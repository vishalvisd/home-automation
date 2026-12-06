import { adminFetch } from "./adminApi";


async function answer(response) {
  if (response.ok) {
    return response.json();
  }

  let message = `HTTP ${response.status}`;

  try {
    const body = await response.json();
    message = body.detail || message;
  } catch {
    // Response did not contain JSON.
  }

  throw new Error(message);
}


// The home's present public address and the 20 before it.
export async function getPublicIp() {
  return answer(await fetch("/api/public-ip"));
}


// Look now instead of waiting for the hourly check.
export async function checkPublicIpNow() {
  return answer(await adminFetch("/api/public-ip/check", { method: "POST" }));
}


// How often the Pi looks, in seconds (10 seconds to 6 hours).
export async function setPublicIpCheckSeconds(seconds) {
  return answer(
    await adminFetch("/api/public-ip/settings", {
      method: "PUT",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ check_seconds: seconds }),
    }),
  );
}
