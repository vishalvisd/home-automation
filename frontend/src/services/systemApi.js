// The Pi's own readings for the banner. Asking is what makes the Pi
// read them; nothing runs on the Pi when no page asks.
export async function getSystemStatus() {
  const response = await fetch("/api/system/status");

  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`);
  }

  return response.json();
}
