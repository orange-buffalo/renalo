import { apiRequest } from "@/api/client";
import { formInput } from "./offlineEntries";

export type IncomeCategory = {
  id: number;
  name: string;
  archived: boolean;
};

export type IncomeCategoryOverview = IncomeCategory & {
  entriesCount: number;
};

export type SaveIncomeCategory = {
  name: string;
};

export type IncomeCategoryMergeSummary = {
  sourceCategory: IncomeCategory;
  incomesCount: number;
  targetCategories: IncomeCategory[];
};

export function fetchIncomeCategories(options?: { includeArchived?: boolean }) {
  const query = options?.includeArchived ? "?includeArchived=true" : "";
  const path = `/api/tracking/income-categories${query}`;
  const load = () => apiRequest<IncomeCategoryOverview[]>(path);
  return query ? load() : formInput("incomeCategories", path, load);
}

export function fetchIncomeCategory(categoryId: number) {
  return apiRequest<IncomeCategory>(
    `/api/tracking/income-categories/${categoryId}`,
  );
}

export function createIncomeCategory(category: SaveIncomeCategory) {
  return apiRequest<IncomeCategory>("/api/tracking/income-categories", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(category),
  });
}

export function updateIncomeCategory(
  categoryId: number,
  category: SaveIncomeCategory,
) {
  return apiRequest<IncomeCategory>(
    `/api/tracking/income-categories/${categoryId}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(category),
    },
  );
}

export function fetchIncomeCategoryMergeSummary(categoryId: number) {
  return apiRequest<IncomeCategoryMergeSummary>(
    `/api/tracking/income-categories/${categoryId}/merge-summary`,
  );
}

export function mergeIncomeCategory(
  categoryId: number,
  targetCategoryId: number,
) {
  return apiRequest<void>(
    `/api/tracking/income-categories/${categoryId}/merge`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ targetCategoryId }),
    },
  );
}

export function archiveIncomeCategory(categoryId: number) {
  return apiRequest<IncomeCategory>(
    `/api/tracking/income-categories/${categoryId}/archive`,
    { method: "POST" },
  );
}

export function unarchiveIncomeCategory(categoryId: number) {
  return apiRequest<IncomeCategory>(
    `/api/tracking/income-categories/${categoryId}/unarchive`,
    { method: "POST" },
  );
}
