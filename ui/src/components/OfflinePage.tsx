import { Plus } from "@untitledui/icons";
import { useNavigate } from "react-router";
import { PageLayout } from "./PageLayout";
import { TableEmptyState } from "./TableEmptyState";
import { Button } from "./untitled/base/buttons/button";

const entryPages = {
  "/expenses": ["Expenses", "expense"],
  "/incomes": ["Incomes", "income"],
  "/transfers": ["Transfers", "transfer"],
} as const;

export function OfflinePage({ path }: { path: string }) {
  const navigate = useNavigate();
  const page = entryPages[path as keyof typeof entryPages];
  return (
    <PageLayout
      title={page?.[0] ?? (path === "/tracking" ? "Dashboard" : "Offline mode")}
      actions={
        page && (
          <Button
            size="sm"
            iconLeading={Plus}
            onPress={() => navigate(`${path}/create`)}
          >
            Add {page[1]}
          </Button>
        )
      }
    >
      <section className="standard-page-panel" role="status">
        <TableEmptyState
          title="You’re offline"
          hint={
            page
              ? "Reconnect to browse and filter your history."
              : "Reconnect to view this page. You can still record expenses, incomes and transfers."
          }
        />
      </section>
    </PageLayout>
  );
}
