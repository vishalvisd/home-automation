// The calls of the Smart Switches tab. They carry no password, by the
// owner's choice: anyone who has the page may switch and save here.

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


function send(method, path, body) {
  return fetch(path, {
    method,
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
}


// The switch boards with their outputs, and the voice commands.
export async function getAppliance() {
  return answer(await fetch("/api/appliance"));
}


export async function setApplianceOutput(boardId, number, on) {
  return answer(
    await send(
      "POST",
      `/api/appliance/${encodeURIComponent(boardId)}/outputs/${number}`,
      { on },
    ),
  );
}


// The spoken names of a board's outputs, the first output first.
export async function saveApplianceNames(boardId, names) {
  return answer(
    await send(
      "PUT",
      `/api/appliance/${encodeURIComponent(boardId)}/names`,
      { output_names: names },
    ),
  );
}


// Voice commands on or off, the wake phrase, free speech on or off.
// What is left out stays as it is.
export async function saveApplianceVoice(change) {
  return answer(await send("PUT", "/api/appliance/voice", change));
}


// The key of the service that understands free speech; empty removes it.
export async function saveApplianceKey(key) {
  return answer(await send("PUT", "/api/appliance/voice/key", { key }));
}
