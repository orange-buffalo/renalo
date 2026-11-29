import { SearchLg } from "@untitledui/icons";

type TableEmptyStateProps = {
  title: string;
  hint?: string;
};

export function TableEmptyState({ title, hint }: TableEmptyStateProps) {
  return (
    <div className="table-empty-state">
      <div className="table-empty-state-icon" aria-hidden="true">
        <SearchLg />
      </div>
      <p>{title}</p>
      {hint && <span className="text-sm text-tertiary">{hint}</span>}
    </div>
  );
}
