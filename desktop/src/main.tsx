import "./index.css";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./App";
import { ApiError } from "./lib/api";
import { inApp } from "./lib/connection";

const client = new QueryClient({
  defaultOptions: {
    queries: {
      // Данные обновляют события демона, поэтому сами по себе они не устаревают.
      staleTime: Infinity,
      refetchOnWindowFocus: false,
      refetchOnReconnect: false,
      networkMode: "always",
      retry: (count, error) => count < 2 && error instanceof ApiError && error.status === 0,
    },
    mutations: { networkMode: "always" },
  },
});

// Контекстное меню страницы («Назад», «Обновить») в окне приложения лишнее, в полях ввода оно нужно.
if (inApp && import.meta.env.PROD) {
  window.addEventListener("contextmenu", (event) => {
    if (!(event.target instanceof Element && event.target.closest("input, textarea"))) event.preventDefault();
  });
}

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <App />
      </QueryClientProvider>
    </StrictMode>,
  );
}
