// The admin password. Looking at the page is open; every button that
// changes something asks for this password, and the backend checks it
// on every such request.
//
// "Admin mode" keeps the password here, in the page's memory only, so
// the buttons stop asking. Closing the browser or the app, or loading
// the page again, forgets it: it is never stored on the device, by the
// owner's choice. Without admin mode each click asks, and the password
// is used for that one click.
//
// The "Over" tab has a password of its own (micApi.js).

import { useSyncExternalStore } from "react";


let password = null;

// What the page shows. "set" is null until the backend has said
// whether an admin password exists. "asking" is the open question
// when a click waits for the password; "setting" opens the form that
// sets the password the first time.
let view = {
  on: false,
  set: null,
  asking: null,
  setting: false,
};

const listeners = new Set();


function publish(changes) {
  view = { ...view, ...changes, on: password !== null };

  for (const listener of listeners) {
    listener();
  }
}


function subscribe(listener) {
  listeners.add(listener);

  return () => listeners.delete(listener);
}


export function useAdmin() {
  return useSyncExternalStore(subscribe, () => view);
}


async function readError(response) {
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
  error.status = response.status;

  return error;
}


function guardHeaders(value, extra = {}) {
  // Percent-encoded, because a header cannot carry every character.
  return {
    ...extra,
    "X-Admin-Passphrase": encodeURIComponent(value),
  };
}


// Open to anyone: whether an admin password has been set.
export async function loadAdminState() {
  try {
    const response = await fetch("/api/admin/passphrase");

    if (!response.ok) {
      throw await readError(response);
    }

    const state = await response.json();

    publish({ set: state.set === true });
  } catch {
    // Not known; the buttons will find out when they are pressed.
    publish({ set: null });
  }
}


// First time only. Whoever sets it knows it, so admin mode is on.
export async function createAdminPassword(value) {
  const response = await fetch("/api/admin/passphrase", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ passphrase: value }),
  });

  if (!response.ok) {
    const error = await readError(response);

    // 409: someone set one in the meantime.
    if (error.status === 409) {
      publish({ set: true, setting: false });
    }

    throw error;
  }

  password = value;
  publish({ set: true, setting: false });
}


async function checkPassword(value) {
  const response = await fetch("/api/admin/passphrase/check", {
    method: "POST",
    headers: guardHeaders(value),
  });

  if (!response.ok) {
    const error = await readError(response);

    // 403: no admin password is set (its file was deleted on the Pi).
    if (error.status === 403) {
      publish({ set: false });
    }

    throw error;
  }
}


export async function changeAdminPassword(current, next) {
  const response = await fetch("/api/admin/passphrase/change", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ current, new: next }),
  });

  if (!response.ok) {
    throw await readError(response);
  }

  // Admin mode goes on with the new one, if it was on.
  if (password !== null) {
    password = next;
    publish({});
  }
}


export function switchOffAdminMode() {
  password = null;
  publish({});
}


export function openSetForm() {
  publish({ setting: true });
}


export function closeSetForm() {
  publish({ setting: false });
}


// Ask for the password with the form AdminGate shows. Answers the
// password, or null when the visitor gives up. "forMode" is the
// question behind the "Admin mode" button: the password is kept.
export function askAdminPassword({ forMode = false } = {}) {
  if (view.asking) {
    return view.asking.promise;
  }

  let finish;

  const promise = new Promise((resolve) => {
    finish = resolve;
  });

  publish({ asking: { forMode, promise, finish } });

  return promise;
}


// Called by the form. Checks the password with the backend first, so
// a wrong one is told in the form; throws if it is refused.
export async function answerAdminPassword(value, keep) {
  await checkPassword(value);

  const asking = view.asking;

  if (keep) {
    password = value;
  }

  publish({ asking: null });
  asking?.finish(value);
}


export function cancelAdminPassword() {
  const asking = view.asking;

  publish({ asking: null });
  asking?.finish(null);
}


// fetch() for every address that changes something. In admin mode it
// sends the kept password; otherwise it asks first.
export async function adminFetch(url, options = {}) {
  let value = password;

  for (;;) {
    if (view.set === false) {
      openSetForm();

      throw new Error("Set the admin password first, then try again.");
    }

    if (value === null) {
      value = await askAdminPassword();

      if (value === null) {
        throw new Error("Not done: the admin password was not given.");
      }
    }

    const response = await fetch(url, {
      ...options,
      headers: guardHeaders(value, options.headers),
    });

    // The password is no longer right (it was changed elsewhere):
    // admin mode ends, and the click asks again.
    if (response.status === 401) {
      password = null;
      publish({});
      value = null;
      continue;
    }

    if (response.status === 403) {
      await loadAdminState();
    }

    return response;
  }
}
