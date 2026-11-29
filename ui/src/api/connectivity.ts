import { useSyncExternalStore } from "react";

let offline = !navigator.onLine;
const changes = new EventTarget();
function update(next: boolean) {
  if (next === offline) return;
  offline = next;
  changes.dispatchEvent(new Event("change"));
}

export class NetworkUnavailable extends Error {}

export async function networkFetch(input: RequestInfo, init?: RequestInit) {
  try {
    const response = await fetch(input, init);
    update(false);
    return response;
  } catch (error) {
    if (!(error instanceof TypeError) || init?.signal?.aborted) throw error;
    update(true);
    throw new NetworkUnavailable("Renalo is unreachable", { cause: error });
  }
}

function probe() {
  if (offline && navigator.onLine) {
    void networkFetch("/api/system-settings", { cache: "no-store" }).catch(
      (error) => {
        if (!(error instanceof NetworkUnavailable))
          console.warn("Connectivity check failed", error);
      },
    );
  }
}
window.addEventListener("offline", () => update(true));
window.addEventListener("online", probe);
window.addEventListener("focus", probe);
window.setInterval(probe, 15000);
export const isOffline = () => offline;
function subscribe(listener: () => void) {
  changes.addEventListener("change", listener);
  return () => changes.removeEventListener("change", listener);
}
export const useOffline = () => useSyncExternalStore(subscribe, isOffline);
