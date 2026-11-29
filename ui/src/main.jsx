import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import Hud from "./Hud.jsx";
import Boot from "./Boot.jsx";
import Orb from "./Orb.jsx";

function initialTheme() {
  try {
    const saved = localStorage.getItem("veda-theme");
    if (saved) return saved;
  } catch { /* storage blocked */ }
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function route(hash) {
  if (hash.startsWith("#/boot")) return "boot";
  if (hash.startsWith("#/orb")) return "orb";
  return "hud";
}

function App() {
  const [page, setPage] = useState(route(window.location.hash));
  useEffect(() => {
    const onHash = () => setPage(route(window.location.hash));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  if (page === "boot") return <Boot />;
  if (page === "orb") return <Orb />;
  return <Hud />;
}

document.documentElement.dataset.theme = initialTheme();
createRoot(document.getElementById("root")).render(<StrictMode><App /></StrictMode>);
