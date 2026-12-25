import { useEffect, useState } from "react";
import { Lightbulb } from "lucide-react";

import { SwitchOutputs, VoiceBox } from "./SwitchOutputs";
import {
  getAppliance,
  saveApplianceKey,
  saveApplianceNames,
  saveApplianceVoice,
  setApplianceOutput,
} from "../services/applianceApi";

// An output can change at any moment, by its wall switch or by voice.
const REFRESH_SECONDS = 3;


// The switch boards: every output with its state, a button for on and
// off and its spoken name, and the voice commands. No password here,
// by the owner's choice.
export default function SmartSwitchesPanel({ active }) {
  const [state, setState] = useState(null);
  const [error, setError] = useState(null);
  const [message, setMessage] = useState(null);
  const [pending, setPending] = useState(null);

  async function refresh() {
    try {
      setState(await getAppliance());
      setError(null);
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  useEffect(() => {
    if (!active) {
      return undefined;
    }

    // At once, and then again and again while the tab is open.
    const first = window.setTimeout(refresh, 0);
    const timer = window.setInterval(refresh, REFRESH_SECONDS * 1000);

    return () => {
      window.clearTimeout(first);
      window.clearInterval(timer);
    };
  }, [active]);

  // One button at a time; what the Pi answers is shown at once.
  async function act(key, work, done) {
    setPending(key);

    try {
      const answered = await work();

      if (answered?.boards) {
        setState(answered);
      } else {
        await refresh();
      }

      setError(null);
      setMessage(done);
    } catch (requestError) {
      setMessage(null);
      setError(requestError.message);
    } finally {
      setPending(null);
    }
  }

  function setOutput(board, number, on) {
    act(
      `output-${board.id}-${number}`,
      async () => {
        await setApplianceOutput(board.id, number, on);
        // The board answers with its new state a moment later; the
        // fresh look that follows should already show it.
        await new Promise((resolve) => setTimeout(resolve, 400));
      },
      `Asked: ${board.output_names[number - 1]} ${on ? "on" : "off"}.`,
    );
  }

  function saveNames(board, names, afterwards) {
    act(
      `outputs-${board.id}`,
      async () => {
        const answered = await saveApplianceNames(board.id, names);

        afterwards();

        return answered;
      },
      "Names saved. They are understood from now on.",
    );
  }

  function saveVoice(change, afterwards) {
    act(
      "voice",
      async () => {
        const answered = await saveApplianceVoice(change);

        if (afterwards) {
          afterwards();
        }

        return answered;
      },
      "Voice settings saved.",
    );
  }

  function saveKey(key, afterwards) {
    act(
      "voice-key",
      async () => {
        const answered = await saveApplianceKey(key);

        if (afterwards) {
          afterwards();
        }

        return answered;
      },
      key ? "The service took the key. It is saved." : "Key removed.",
    );
  }

  const boards = state?.boards || [];

  return (
    <section className="mt-8 rounded-3xl border border-coffee/15 bg-ivory p-6 shadow-sm">
      <div className="flex items-start gap-4">
        <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-coffee text-white">
          <Lightbulb size={23} />
        </div>

        <div>
          <h2 className="text-xl font-semibold text-slate-950">
            Smart Switches
          </h2>

          <p className="mt-1 text-sm text-slate-600">
            The lights and fans on the switch boards. Switch them
            here, at the wall switch, or by voice.
          </p>
        </div>
      </div>

      {error && (
        <p className="mt-6 text-sm text-red-700">{error}</p>
      )}

      {message && !error && (
        <p className="mt-6 text-sm text-emerald-700">{message}</p>
      )}

      {state && boards.length === 0 && (
        <p className="mt-6 rounded-2xl bg-coffee/5 p-4 text-sm text-slate-600">
          No switch board has joined yet.
        </p>
      )}

      {boards.length > 0 && (
        <div className="mt-6 grid gap-5 lg:grid-cols-2">
          {boards.map((board) => (
            <article
              key={board.id}
              className="rounded-2xl border border-coffee/15 p-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h3 className="font-semibold text-slate-950">
                    {board.name || board.id}
                  </h3>

                  {board.name && (
                    <p className="text-xs text-slate-500">{board.id}</p>
                  )}
                </div>

                <span
                  className={`rounded-full px-3 py-1 text-xs font-semibold ${
                    board.connected
                      ? "bg-emerald-100 text-emerald-700"
                      : "bg-amber-100 text-amber-700"
                  }`}
                >
                  {board.connected ? "Connected" : "Not connected"}
                </span>
              </div>

              <SwitchOutputs
                module={board}
                pending={pending}
                onSetOutput={setOutput}
                onSaveNames={saveNames}
              />
            </article>
          ))}
        </div>
      )}

      {state && boards.length > 0 && (
        <VoiceBox
          settings={state.settings}
          voice={state.voice}
          pending={pending}
          onSave={saveVoice}
          onSaveKey={saveKey}
        />
      )}
    </section>
  );
}
