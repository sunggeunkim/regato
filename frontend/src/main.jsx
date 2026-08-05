import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { AuthProvider } from "./contexts/AuthContext.jsx";
import App, { preloadPageFor } from "./App.jsx";
import "./styles/globals.css";

// Start the page this URL names now, so its chunk is on its way while the auth
// check is still in the air rather than after it answers.
preloadPageFor(window.location.pathname);

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <App />
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
);
