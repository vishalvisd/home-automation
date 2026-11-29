async function handleResponse(response) {
  if (response.ok) {
    return response.json();
  }

  let message = `HTTP ${response.status}`;

  try {
    const body = await response.json();

    if (Array.isArray(body.detail)) {
      // FastAPI validation errors arrive as a list.
      message = body.detail
        .map((item) => item.msg)
        .join(" ");
    } else {
      message = body.detail || message;
    }
  } catch {
    // Response did not contain JSON.
  }

  throw new Error(message);
}


function query(values) {
  return new URLSearchParams(values).toString();
}


// Cameras, which sources can be read, the limit and a running download.
export async function getRecordingsStatus() {
  const response = await fetch("/api/cameras/recordings/status");
  return handleResponse(response);
}


// The clips of one camera and day. From the disk copy this wakes the disk.
export async function getDayClips(source, camera, day) {
  const response = await fetch(
    `/api/cameras/recordings/clips?${query({ source, camera, day })}`,
  );

  return handleResponse(response);
}


// What a download would hold and whether it may start now.
// "start" is India time, like 2026-11-28T14:00.
export async function checkStretch(source, camera, start, minutes) {
  const response = await fetch(
    `/api/cameras/recordings/check?${query({ source, camera, start, minutes })}`,
  );

  return handleResponse(response);
}


// The address the browser downloads the joined file from.
export function downloadAddress(source, camera, start, minutes) {
  return `/api/cameras/recordings/download?${query({ source, camera, start, minutes })}`;
}
