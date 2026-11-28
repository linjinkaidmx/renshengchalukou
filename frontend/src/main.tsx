import React from "react";
import ReactDOM from "react-dom/client";
import { AppProviders } from "./app/AppProviders";
import { App } from "./app/App";
import "./styles/tokens.css";
import "./styles/global.css";
import "./styles/ask.css";
import "./styles/v2.css";
import "./styles/desktop-game.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <AppProviders><App /></AppProviders>
  </React.StrictMode>,
);
