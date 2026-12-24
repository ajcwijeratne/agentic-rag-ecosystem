import React from "react";
import { createRoot } from "react-dom/client";
import "./api.js";
import "./theme.js";
import { Layout } from "./components/Layout.jsx";
import { ApxErrorBoundary } from "./components/Shared.jsx";
import { AuthProvider } from "./context.jsx";

function App() {
  return (
    <AuthProvider>
      <Layout />
    </AuthProvider>
  );
}

const rootEl = document.getElementById("root");
if (rootEl) {
  createRoot(rootEl).render(
    <ApxErrorBoundary>
      <App />
    </ApxErrorBoundary>
  );
}
