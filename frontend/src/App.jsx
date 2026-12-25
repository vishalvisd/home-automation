import { useEffect, useState } from "react";

import AdminGate from "./components/AdminGate";
import AutomationsPanel from "./components/AutomationsPanel";
import CameraPanel from "./components/CameraPanel";
import LiveViewPanel from "./components/LiveViewPanel";
import MicPanel from "./components/MicPanel";
import PublicIpPanel from "./components/PublicIpPanel";
import RecordingsPanel from "./components/RecordingsPanel";
import RelayCard from "./components/RelayCard";
import SmartSwitchesPanel from "./components/SmartSwitchesPanel";
import SystemBanner from "./components/SystemBanner";
import WateringPanel from "./components/WateringPanel";
import { RELAYS } from "./config/relays";
import { setPageTab } from "./services/pageCalls";

const TABS = [
  {
    key: "relays",
    label: "Relay Controls",
  },
  {
    key: "switches",
    label: "Smart Switches",
  },
  {
    key: "cameras",
    label: "CCTV Cameras",
  },
  {
    key: "live",
    label: "Live View",
  },
  {
    key: "recordings",
    label: "Recordings",
  },
  {
    key: "watering",
    label: "Panel Cleaning and Plant Watering",
  },
  {
    key: "mics",
    label: "Over",
  },
  {
    key: "automations",
    label: "Automations",
  },
  {
    key: "publicip",
    label: "Public IP",
  },
];

// The address can ask for a tab, for example "/?tab=live". The Android
// app opens the page that way so it starts on Live View. Without it, or
// with a name that is not a tab, the page starts on the relays as before.
function startingTab() {
  const asked = new URLSearchParams(window.location.search).get("tab");

  return TABS.some((tab) => tab.key === asked) ? asked : "relays";
}

export default function App() {
  const [activeTab, setActiveTab] = useState(startingTab);

  // The page tells the Pi with each call which tab is open.
  useEffect(() => {
    setPageTab(activeTab);
  }, [activeTab]);

  return (
    <main className="min-h-screen bg-ivory text-slate-950">
      <div className="mx-auto max-w-7xl px-5 py-4 sm:px-8 lg:py-6">
        <SystemBanner />

        {/*
          Looking is open; every button that changes something asks
          for the admin password, unless admin mode is switched on
          here.
        */}
        <AdminGate />

        <nav
          className="mt-4 overflow-x-auto pb-1"
          aria-label="Home automation sections"
        >
          <div
            className="flex min-w-max gap-2 rounded-2xl bg-ivory p-2 shadow-sm ring-1 ring-coffee/15"
            role="tablist"
          >
            {TABS.map((tab) => {
              const selected =
                activeTab === tab.key;

              return (
                <button
                  key={tab.key}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  onClick={() =>
                    setActiveTab(tab.key)
                  }
                  className={`shrink-0 whitespace-nowrap rounded-xl px-4 py-2.5 text-sm font-semibold transition ${
                    selected
                      ? "bg-coffee text-white shadow-sm"
                      : "text-slate-600 hover:bg-coffee/10 hover:text-slate-950"
                  }`}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>
        </nav>

        <div
          className={
            activeTab === "relays"
              ? "block"
              : "hidden"
          }
        >
          <section className="mt-8 grid gap-5 md:grid-cols-2 xl:grid-cols-3">
            {RELAYS.map((relay) => (
              <RelayCard
                key={relay.key}
                relay={relay}
              />
            ))}
          </section>

          <p className="mt-6 text-center text-xs text-slate-500">
            Relay state is intentionally not persisted or inferred.
          </p>
        </div>

        <div
          className={
            activeTab === "switches"
              ? "block"
              : "hidden"
          }
        >
          <SmartSwitchesPanel active={activeTab === "switches"} />
        </div>

        <div
          className={
            activeTab === "cameras"
              ? "block"
              : "hidden"
          }
        >
          <CameraPanel />
        </div>

        <div
          className={
            activeTab === "live"
              ? "block"
              : "hidden"
          }
        >
          <LiveViewPanel active={activeTab === "live"} />
        </div>

        <div
          className={
            activeTab === "recordings"
              ? "block"
              : "hidden"
          }
        >
          <RecordingsPanel active={activeTab === "recordings"} />
        </div>

        <div
          className={
            activeTab === "watering"
              ? "block"
              : "hidden"
          }
        >
          <WateringPanel />
        </div>

        <div
          className={
            activeTab === "mics"
              ? "block"
              : "hidden"
          }
        >
          <MicPanel active={activeTab === "mics"} />
        </div>

        <div
          className={
            activeTab === "automations"
              ? "block"
              : "hidden"
          }
        >
          <AutomationsPanel />
        </div>

        <div
          className={
            activeTab === "publicip"
              ? "block"
              : "hidden"
          }
        >
          <PublicIpPanel active={activeTab === "publicip"} />
        </div>

        {/*
          The credit line, at the foot of every tab. Blue by the
          owner's choice: the one place where blue is used.
        */}
        <footer className="mt-8 text-center text-xs text-blue-700">
          Designed and developed by{" "}
          <strong className="font-bold">Vishal Daga</strong>. All rights
          reserved.
        </footer>
      </div>
    </main>
  );
}