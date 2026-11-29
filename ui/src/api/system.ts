import { apiRequest } from "@/api/client";
import { formInput } from "./offlineEntries";

export type SystemSettings = {
  publicUrl: string;
  aiChatEnabled: boolean;
};

export async function fetchSystemSettings() {
  return formInput("settings", "/api/system-settings", () =>
    apiRequest<SystemSettings>("/api/system-settings"),
  );
}
