// Two things the page adds to each of its calls to the Pi, so the Pi
// can tell the devices that use the page apart and say which tab each
// has open (shown to the owner inside one tab, behind its passphrase):
//
//   X-Page-Id     a name this page made up for this browser the first
//                 time, and kept in the browser
//   X-Page-Tab    the tab that is open
//   X-Page-Shown  1 while the page is on screen, 0 in the background
//
// The made-up name is no secret and opens nothing. It is not the admin
// password, which is never kept on a device.
const STORAGE_KEY = "page-id";

// The address can ask for a tab ("/?tab=live"); the page tells the
// rest through setPageTab.
let tab = new URLSearchParams(window.location.search).get("tab") || "relays";


function makeId() {
  const letters = "abcdefghijklmnopqrstuvwxyz0123456789";
  const numbers = new Uint8Array(16);

  window.crypto.getRandomValues(numbers);

  return Array.from(numbers, (number) => letters[number % letters.length])
    .join("");
}


function readId() {
  try {
    const kept = window.localStorage.getItem(STORAGE_KEY);

    if (kept && /^[a-z0-9]{8,40}$/.test(kept)) {
      return kept;
    }

    const made = makeId();

    window.localStorage.setItem(STORAGE_KEY, made);

    return made;
  } catch {
    // A browser that keeps nothing (private window): a name for as
    // long as the page is open.
    return makeId();
  }
}


const id = readId();


// Called by the page whenever another tab is opened.
export function setPageTab(key) {
  tab = key;
}


// Makes every call to the Pi's own addresses carry the three headers.
// Calls to anywhere else (the video connection) are left alone.
export function installPageCalls() {
  const plainFetch = window.fetch.bind(window);

  window.fetch = (input, init) => {
    const own =
      typeof input === "string"
      && (input.startsWith("/api/") || input === "/health");

    if (!own) {
      return plainFetch(input, init);
    }

    const headers = new Headers(init?.headers);

    headers.set("X-Page-Id", id);
    headers.set("X-Page-Tab", tab);
    headers.set(
      "X-Page-Shown",
      document.visibilityState === "visible" ? "1" : "0",
    );

    return plainFetch(input, { ...init, headers });
  };
}
