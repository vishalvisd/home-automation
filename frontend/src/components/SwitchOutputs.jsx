import { useState } from "react";
import { Save } from "lucide-react";

import { saveMicModule, setMicOutput } from "../services/micApi";


// The outputs of a module that switches things (the appliance): what
// each is now, a button for on and off, and the name it is called by
// in a voice command. Shown inside the module's card in the Over tab.
export function SwitchOutputs({ module, pending, act }) {
  const [typed, setTyped] = useState(null);

  const names = typed ?? module.output_names;
  const states = module.output_states || [];
  const switches = module.switch_states || [];
  const changed = typed !== null
    && typed.some((name, index) => name !== module.output_names[index]);

  function setOutput(number, on) {
    act(
      `output-${module.id}-${number}`,
      async () => {
        await setMicOutput(module.id, number, on);
        // The module answers with its new state a moment later; the
        // fresh look that follows should already show it.
        await new Promise((resolve) => setTimeout(resolve, 400));
      },
      `Asked: ${module.output_names[number - 1]} ${on ? "on" : "off"}.`,
    );
  }

  function saveNames() {
    act(
      `outputs-${module.id}`,
      async () => {
        await saveMicModule(module.id, {
          name: module.name,
          enabled: module.enabled,
          output_names: names,
        });
        setTyped(null);
      },
      "Names saved. They are listened for from now on.",
    );
  }

  return (
    <div className="mt-4 rounded-2xl bg-coffee/5 p-4 text-sm">
      <p className="font-semibold text-slate-900">Outputs</p>

      <div className="mt-3 grid gap-2">
        {names.map((name, index) => {
          const number = index + 1;
          const on = states[index];

          return (
            <div key={number} className="flex flex-wrap items-center gap-2">
              <span className="w-4 text-slate-500">{number}</span>

              <input
                type="text"
                value={name}
                onChange={(event) =>
                  setTyped(
                    names.map((old, at) =>
                      (at === index ? event.target.value : old)),
                  )
                }
                maxLength={30}
                aria-label={`Spoken name of output ${number}`}
                className="min-w-0 flex-1 rounded-lg border border-coffee/30 bg-ivory px-2 py-1"
              />

              <span
                className={`w-12 rounded-full px-2 py-0.5 text-center text-xs font-semibold ${
                  on === true
                    ? "bg-emerald-100 text-emerald-700"
                    : "bg-coffee/10 text-slate-600"
                }`}
                title={
                  switches[index] === undefined
                    ? undefined
                    : `Its wall switch is ${switches[index] ? "on" : "off"}`
                }
              >
                {on === true ? "On" : on === false ? "Off" : "?"}
              </span>

              <button
                type="button"
                onClick={() => setOutput(number, true)}
                disabled={pending !== null || !module.connected}
                className="rounded-lg bg-coffee px-3 py-1 font-semibold text-white disabled:opacity-50"
              >
                On
              </button>

              <button
                type="button"
                onClick={() => setOutput(number, false)}
                disabled={pending !== null || !module.connected}
                className="rounded-lg border border-coffee/30 px-3 py-1 font-semibold text-slate-700 disabled:opacity-50"
              >
                Off
              </button>
            </div>
          );
        })}
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={saveNames}
          disabled={pending !== null || !changed}
          className="flex items-center gap-2 rounded-lg bg-coffee px-3 py-1.5 font-semibold text-white disabled:opacity-50"
        >
          <Save size={14} />
          Save names
        </button>

        <span className="text-xs text-slate-500">
          The name is what you say: plain English words, no digits.
        </span>
      </div>
    </div>
  );
}


// Voice commands: on or off, the wake phrase, free speech through the
// cloud service, and the last commands the Pi heard. Shown once, when
// some module switches things.
export function VoiceBox({ settings, voice, pending, onSave, onSaveKey }) {
  const [typed, setTyped] = useState(null);
  const [key, setKey] = useState("");

  const cloud = voice?.cloud;
  const cloudOn = settings.voice_cloud_enabled !== false;

  const phrase = typed ?? settings.wake_phrase ?? "";
  const enabled = settings.voice_enabled !== false;
  const heard = voice?.heard || [];

  return (
    <div className="mt-5 rounded-2xl bg-coffee/5 p-4 text-sm text-slate-700">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <span className="font-semibold text-slate-900">Voice commands</span>

        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={enabled}
            disabled={pending !== null}
            onChange={(event) =>
              onSave({ voice_enabled: event.target.checked })
            }
          />
          Listen for them
        </label>

        <label className="flex items-center gap-2">
          Wake phrase
          <input
            type="text"
            value={phrase}
            onChange={(event) => setTyped(event.target.value)}
            maxLength={40}
            className="w-36 rounded-lg border border-coffee/30 bg-ivory px-2 py-1"
          />
        </label>

        <button
          type="button"
          onClick={() => onSave({ wake_phrase: phrase }, () => setTyped(null))}
          disabled={
            pending !== null
            || typed === null
            || typed.trim() === settings.wake_phrase
          }
          className="flex items-center gap-2 rounded-lg bg-coffee px-3 py-1.5 font-semibold text-white disabled:opacity-50"
        >
          <Save size={14} />
          Save
        </button>

        {voice && enabled && !voice.available && (
          <span className="rounded-full bg-amber-100 px-3 py-1 text-amber-700">
            {voice.unavailable_reason}
          </span>
        )}
      </div>

      <p className="mt-3 text-xs text-slate-500">
        Say "{settings.wake_phrase} switch on light one", or
        "turn off" and the name of an output. These fixed sentences
        the Pi understands by itself; nothing leaves the house for
        them.
      </p>

      <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-3 border-t border-coffee/15 pt-4">
        <span className="font-semibold text-slate-900">Free speech</span>

        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={cloudOn}
            disabled={pending !== null}
            onChange={(event) =>
              onSave({ voice_cloud_enabled: event.target.checked })
            }
          />
          Understand any wording
        </label>

        <span
          className={`rounded-full px-3 py-1 ${
            cloud?.key_set
              ? "bg-emerald-100 text-emerald-700"
              : "bg-amber-100 text-amber-700"
          }`}
        >
          {cloud?.key_set ? "Key is set" : "No key yet"}
        </span>

        <label className="flex items-center gap-2">
          {cloud?.key_set ? "New key" : "Key"}
          <input
            type="password"
            value={key}
            onChange={(event) => setKey(event.target.value)}
            autoComplete="off"
            maxLength={300}
            className="w-40 rounded-lg border border-coffee/30 bg-ivory px-2 py-1"
          />
        </label>

        <button
          type="button"
          onClick={() => onSaveKey(key.trim(), () => setKey(""))}
          disabled={pending !== null || key.trim() === ""}
          className="flex items-center gap-2 rounded-lg bg-coffee px-3 py-1.5 font-semibold text-white disabled:opacity-50"
        >
          <Save size={14} />
          Save key
        </button>

        {cloud?.key_set && (
          <button
            type="button"
            onClick={() => {
              if (window.confirm("Remove the key? Only the fixed sentences work then.")) {
                onSaveKey("");
              }
            }}
            disabled={pending !== null}
            className="rounded-lg border border-coffee/30 px-3 py-1.5 font-semibold text-slate-700 disabled:opacity-50"
          >
            Remove key
          </button>
        )}
      </div>

      <p className="mt-3 text-xs text-slate-500">
        After "{settings.wake_phrase}" say it any way, in English,
        Hindi or both: "put the first light on", "दोनों पंखे बंद कर
        दो". Only those few seconds are sent to Google (Gemini), which
        may use them to improve its service. The key is a free Gemini
        API key; it is kept on the Pi and never shown again.
      </p>

      {cloudOn && cloud?.key_set && cloud.last_error && (
        <p className="mt-2 text-xs text-amber-700">{cloud.last_error}</p>
      )}

      {heard.length > 0 && (
        <ul className="mt-3 grid gap-1 text-xs text-slate-600">
          {heard.slice(0, 6).map((line, index) => (
            <li key={`${line.at}-${index}`}>
              {line.at.slice(11, 19)} "{line.heard}"
              {line.result !== "done" && ` (${line.result})`}
              {line.by === "cloud"
                && ` · free speech, ${line.sound_seconds} s sent`}
              {line.by === "cloud" && line.answer_seconds !== undefined
                && `, answered in ${line.answer_seconds} s, ${Math.round(line.sure * 100)}% sure`}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
