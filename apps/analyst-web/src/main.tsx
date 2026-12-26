import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";

import { App } from "./App";
import { applyTheme, readStoredTheme } from "./theme";
import { WorkspaceProvider } from "./workspace";
import "./styles.css";
import "./features/copilot/copilot.css";
import "./features/harness/harness.css";

applyTheme(readStoredTheme());

const container = document.getElementById("root");
if (!container) {
  throw new Error("root container is missing");
}

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 30_000, refetchOnWindowFocus: false } },
});

createRoot(container).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <WorkspaceProvider>
          <App />
        </WorkspaceProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
