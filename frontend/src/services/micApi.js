// Everything about the room microphones is guarded by a passphrase of
// its own, checked by the backend on every request. It is kept here in
// memory only: reloading the page forgets it, and it is asked for again.
let passphrase = null;


export function hasPassphrase() {
  return passphrase !== null;
}


export function forgetPassphrase() {
  passphrase = null;
}


function guardHeaders(extra = {}) {
  // Percent-encoded, because a header cannot carry every character.
  return {
    ...extra,
    "X-Mics-Passphrase": encodeURIComponent(passphrase ?? ""),
  };
}


async function failure(response) {
  let message = `HTTP ${response.status}`;

  try {
    const body = await response.json();

    if (Array.isArray(body.detail)) {
      // FastAPI validation errors arrive as a list.
      message = body.detail.map((item) => item.msg).join(" ");
    } else {
      message = body.detail || message;
    }
  } catch {
    // Response did not contain JSON.
  }

  const error = new Error(message);
  // 401: wrong passphrase. 403: none has been set yet.
  error.status = response.status;

  return error;
}


async function handleResponse(response) {
  if (response.ok) {
    return response.json();
  }

  throw await failure(response);
}


// Open to anyone: { set: true } once a passphrase exists.
export async function getPassphraseState() {
  const response = await fetch("/api/mics/passphrase");
  return handleResponse(response);
}


// First time only. The backend refuses when one is already set.
export async function createPassphrase(value) {
  const response = await fetch("/api/mics/passphrase", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ passphrase: value }),
  });

  const result = await handleResponse(response);
  passphrase = value;

  return result;
}


// Keeps the passphrase for this page if the backend accepts it.
export async function unlock(value) {
  passphrase = value;

  try {
    const response = await fetch("/api/mics/passphrase/check", {
      method: "POST",
      headers: guardHeaders(),
    });

    return await handleResponse(response);
  } catch (error) {
    passphrase = null;
    throw error;
  }
}


// Replaces the passphrase; the present one must be given. This page
// goes on with the new one.
export async function changePassphrase(current, next) {
  const response = await fetch("/api/mics/passphrase/change", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ current, new: next }),
  });

  const result = await handleResponse(response);
  passphrase = next;

  return result;
}


export async function getMicStatus() {
  const response = await fetch("/api/mics/status", {
    headers: guardHeaders(),
  });

  return handleResponse(response);
}


export async function getMicSettings() {
  const response = await fetch("/api/mics/settings", {
    headers: guardHeaders(),
  });

  return handleResponse(response);
}


// The settings that are not about one module.
export async function saveMicSettings(settings) {
  const response = await fetch("/api/mics/settings", {
    method: "PUT",
    headers: guardHeaders({
      "Content-Type": "application/json",
    }),
    body: JSON.stringify(settings),
  });

  return handleResponse(response);
}


// A module's room name, and whether it is switched on.
// "send" is the size the module sends its sound in: auto, full, small
// or smallest. "power" is its sending power: auto, full or low. Left
// out, each stays as it is. "output_names" are the spoken names of the
// outputs of a module that switches things.
export async function saveMicModule(
  moduleId,
  { name, enabled, send, power, output_names },
) {
  const response = await fetch(`/api/mics/modules/${moduleId}`, {
    method: "PUT",
    headers: guardHeaders({
      "Content-Type": "application/json",
    }),
    body: JSON.stringify({ name, enabled, send, power, output_names }),
  });

  return handleResponse(response);
}


// Ask a module to start again, as after a power cut. It is away for
// about ten seconds.
export async function restartMicModule(moduleId) {
  const response = await fetch(`/api/mics/modules/${moduleId}/restart`, {
    method: "POST",
    headers: guardHeaders(),
  });

  return handleResponse(response);
}


// Switch one output of a module that switches things on or off, as a
// voice command would.
export async function setMicOutput(moduleId, number, on) {
  const response = await fetch(
    `/api/mics/modules/${moduleId}/outputs/${number}`,
    {
      method: "POST",
      headers: guardHeaders({
        "Content-Type": "application/json",
      }),
      body: JSON.stringify({ on }),
    },
  );

  return handleResponse(response);
}


// Whether voice commands are listened for, and the last ones heard.
export async function getVoiceStatus() {
  const response = await fetch("/api/mics/voice", {
    headers: guardHeaders(),
  });

  return handleResponse(response);
}


// Give the key of the cloud service that understands freely spoken
// requests; an empty one takes it away. The Pi tries a new key with
// the service first, and never sends it back.
export async function saveVoiceKey(key) {
  const response = await fetch("/api/mics/voice/key", {
    method: "PUT",
    headers: guardHeaders({
      "Content-Type": "application/json",
    }),
    body: JSON.stringify({ key }),
  });

  return handleResponse(response);
}


export async function removeMicModule(moduleId) {
  const response = await fetch(`/api/mics/modules/${moduleId}`, {
    method: "DELETE",
    headers: guardHeaders(),
  });

  return handleResponse(response);
}


// The module's sound as it arrives, without end: raw samples, 16-bit,
// low byte first, mono, 16000 a second. Abort the signal to stop.
export async function openMicLive(moduleId, signal) {
  const response = await fetch(`/api/mics/modules/${moduleId}/live`, {
    headers: guardHeaders(),
    signal,
  });

  if (!response.ok) {
    throw await failure(response);
  }

  return response;
}


// Who uses the page: the devices seen, who is on it now, and the
// newest lines of what they did.
export async function getVisitors(limit = 100) {
  const response = await fetch(`/api/mics/visitors?limit=${limit}`, {
    headers: guardHeaders(),
  });

  return handleResponse(response);
}


// Give a device a name; an empty name takes it away.
export async function nameVisitor(key, name) {
  const response = await fetch(
    `/api/mics/visitors/${encodeURIComponent(key)}`,
    {
      method: "PUT",
      headers: guardHeaders({
        "Content-Type": "application/json",
      }),
      body: JSON.stringify({ name }),
    },
  );

  return handleResponse(response);
}


// What the USB disk holds of one module for one day ("2026-12-06",
// India time): its unbroken stretches of sound. This wakes the disk.
export async function getMicDiskDay(moduleId, day) {
  const query = new URLSearchParams({ day });

  const response = await fetch(
    `/api/mics/modules/${moduleId}/disk?${query}`,
    {
      headers: guardHeaders(),
    },
  );

  return handleResponse(response);
}


// The stored sound between two moments (seconds since 1970), as a
// file: { blob, name }. "ram" reads what is still in RAM; "disk" wakes
// the USB disk and reads the copy there.
export async function downloadMicSound(
  moduleId,
  { start, end, format, level, source = "ram" },
) {
  const query = new URLSearchParams({
    start: String(start),
    end: String(end),
    format,
    level: level ? "true" : "false",
    source,
  });

  const response = await fetch(
    `/api/mics/modules/${moduleId}/download?${query}`,
    {
      headers: guardHeaders(),
    },
  );

  if (!response.ok) {
    throw await failure(response);
  }

  const named = /filename="([^"]+)"/.exec(
    response.headers.get("Content-Disposition") || "",
  );

  return {
    blob: await response.blob(),
    name: named ? named[1] : `microphone.${format}`,
  };
}
