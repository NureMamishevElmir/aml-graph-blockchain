import { useEffect, useState } from "react";

/** Мінімальний маршрутизатор на location.hash: #/cases, #/cases/5 тощо. */
export function useRoute(): string[] {
  const parse = () => (window.location.hash.replace(/^#\/?/, "") || "cases").split("/").filter(Boolean);
  const [route, setRoute] = useState<string[]>(parse);
  useEffect(() => {
    const on = () => setRoute(parse());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}

export const go = (path: string) => {
  window.location.hash = "#/" + path.replace(/^\//, "");
};
