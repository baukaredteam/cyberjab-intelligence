import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { useCustomers, useMe } from "./api/hooks";
import type { Customer } from "./api/client";

export type IdentityKey = "analyst" | "reviewer" | "limited" | "steward";

export const IDENTITIES: Record<IdentityKey, { label: string; email: string }> =
  import.meta.env.DEV
    ? {
        analyst: { label: "Аналитик", email: "analyst@cyberjab.local" },
        reviewer: { label: "Ревьюер", email: "reviewer@cyberjab.local" },
        limited: { label: "Аналитик (только A)", email: "limited@cyberjab.local" },
        steward: { label: "Стюард", email: "steward@cyberjab.local" },
      }
    : ({} as Record<IdentityKey, { label: string; email: string }>);

type Workspace = {
  identity: IdentityKey;
  setIdentity: (identity: IdentityKey) => void;
  devEmail: string;
  customerId: string | null;
  setCustomerId: (id: string) => void;
  customers: Customer[];
  customersStatus: "pending" | "error" | "success";
  customersError: unknown;
  roles: string[];
  meStatus: "pending" | "error" | "success";
};

const WorkspaceContext = createContext<Workspace | null>(null);

export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const [identity, setIdentityState] = useState<IdentityKey>("analyst");
  const [customerId, setCustomerId] = useState<string | null>(null);
  const devEmail = import.meta.env.DEV ? IDENTITIES[identity].email : "";
  const meQuery = useMe({ identity, devEmail });
  const customersQuery = useCustomers({ identity, devEmail });
  const customers = customersQuery.data ?? [];
  const roles = meQuery.data?.roles ?? [];

  const setIdentity = (next: IdentityKey) => {
    setCustomerId(null);
    setIdentityState(next);
  };

  useEffect(() => {
    if (customers.length === 0) {
      return;
    }
    if (!customerId || !customers.some((customer) => customer.id === customerId)) {
      setCustomerId(customers[0]!.id);
    }
  }, [customers, customerId]);

  const value = useMemo<Workspace>(
    () => ({
      identity,
      setIdentity,
      devEmail,
      customerId,
      setCustomerId,
      customers,
      customersStatus: customersQuery.status,
      customersError: customersQuery.error,
      roles,
      meStatus: meQuery.status,
    }),
    [
      identity,
      devEmail,
      customerId,
      customers,
      customersQuery.status,
      customersQuery.error,
      roles,
      meQuery.status,
    ],
  );

  return <WorkspaceContext.Provider value={value}>{children}</WorkspaceContext.Provider>;
}

export function useWorkspace(): Workspace {
  const workspace = useContext(WorkspaceContext);
  if (!workspace) {
    throw new Error("useWorkspace must be used inside WorkspaceProvider");
  }
  return workspace;
}
