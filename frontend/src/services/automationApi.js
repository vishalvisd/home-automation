// The automation scripts can run anything on the Pi, so every address
// of theirs, the ones that only show a script included, asks for the
// admin password (adminApi.js). The Automations tab is shown only
// while admin mode is on, so these calls send the kept password.
import { adminFetch } from "./adminApi";


async function handleResponse(response) {
  if (response.ok) {
    return response.json();
  }

  let message = response.statusText;

  try {
    const body = await response.json();
    message = body.detail || message;
  } catch {
    // Response did not contain JSON.
  }

  throw new Error(message);
}


export async function getAutomations() {
  const response = await adminFetch("/api/automations");

  return handleResponse(response);
}


export async function getAutomation(key) {
  const response = await adminFetch(`/api/automations/${key}`);

  return handleResponse(response);
}


export async function saveAutomation(key, source) {
  const response = await adminFetch(`/api/automations/${key}`, {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ source }),
  });

  return handleResponse(response);
}


export async function restoreAutomation(key) {
  const response = await adminFetch(
    `/api/automations/${key}/restore`,
    {
      method: "POST",
    },
  );

  return handleResponse(response);
}


export async function runAutomation(key) {
  const response = await adminFetch(
    `/api/automations/${key}/run`,
    {
      method: "POST",
    },
  );

  return handleResponse(response);
}
