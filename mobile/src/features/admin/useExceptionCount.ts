/**
 * The count on the Exceptions link — the same sum the portal's aside badge shows: every
 * exception queue on the dashboard summary added up (pending payments, failed OTPs, low stock,
 * stale indents, overdue and declined pregnancy checks).
 */

import { useAdminDashboardSummaryQuery } from '@api/endpoints';

export function useExceptionCount(): number {
  const summary = useAdminDashboardSummaryQuery(undefined, { pollingInterval: 120_000 });
  const exceptions = (summary.data?.exceptions ?? {}) as Record<
    string,
    { count?: number } | undefined
  >;
  return Object.values(exceptions).reduce((sum, queue) => sum + (queue?.count ?? 0), 0);
}
