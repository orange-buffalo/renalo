import { showNotification } from "./untitled/application/notifications/notifications";

export function notifyQueued() {
  showNotification({
    tone: "info",
    title: "Saved on this device",
    description:
      "Open the account menu to see how many changes are waiting to sync.",
  });
}
