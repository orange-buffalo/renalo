import { useSyncExternalStore } from "react";
import { backendUnavailable, fetchWithDeadline } from "./reachability";

let offline = !navigator.onLine;
let failures = 0;
const changes = new EventTarget();
function update(next: boolean) {
  if (next) failures++;
  if (next === offline) return;
  offline = next;
  changes.dispatchEvent(new Event("change"));
}

export class NetworkUnavailable extends Error {}

export async function networkFetch(
  input: RequestInfo,
  init?: RequestInit,
  shortRequest = false,
) {
  try {
    const response = await (shortRequest ? fetchWithDeadline : fetch)(
      input,
      init,
    );
    const html = response.headers.get("Content-Type")?.includes("text/html");
    // A handler can fail independently (e.g. one invalid report). Check the
    // backend before interrupting other pages for an application-level 500.
    if (response.status === 500 && !html) {
      await probe();
      if (offline) throw new NetworkUnavailable("Renalo is unavailable");
    } else if (backendUnavailable(response.status) || (response.ok && html)) {
      throw new NetworkUnavailable("Renalo is unavailable");
    }
    return response;
  } catch (error) {
    if (
      init?.signal?.aborted ||
      (!(error instanceof TypeError) &&
        !(error instanceof NetworkUnavailable) &&
        !(error instanceof DOMException && error.name === "TimeoutError"))
    )
      throw error;
    update(true);
    throw new NetworkUnavailable("Renalo is unreachable", { cause: error });
  }
}

let probing: Promise<void> | undefined;
function probe() {
  if (document.visibilityState !== "visible") return;
  probing ??= checkReachability().finally(() => {
    probing = undefined;
  });
  return probing;
}
async function checkReachability() {
  const before = failures;
  try {
    const response = await fetchWithDeadline("/api/reachability", {
      cache: "no-store",
      redirect: "error",
    });
    const reachable =
      response.status === 204 &&
      response.headers.get("X-Renalo-Reachable") === "1";
    if (!reachable || before === failures) update(!reachable);
  } catch (error) {
    if (!(error instanceof TypeError || error instanceof DOMException))
      console.warn("Connectivity check failed", error);
    update(true);
  }
}
window.addEventListener("offline", () => update(true));
window.addEventListener("online", probe);
window.addEventListener("focus", probe);
document.addEventListener("visibilitychange", probe);
window.setInterval(probe, 15000);
export const isOffline = () => offline;
function subscribe(listener: () => void) {
  changes.addEventListener("change", listener);
  return () => changes.removeEventListener("change", listener);
}
export const useOffline = () => useSyncExternalStore(subscribe, isOffline);
