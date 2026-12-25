import "@fontsource-variable/archivo/wdth.css";
import "@/styles/tokens.css";
import "@/styles/base.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import GhostMode from "../index";

createRoot(document.getElementById("root")!).render(<StrictMode><GhostMode /></StrictMode>);
