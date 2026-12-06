// Копіює ../deployments/localhost.json у public/deployments.json (резервна конфігурація, якщо API недоступне).
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const src = path.resolve(here, "..", "..", "deployments", "localhost.json");
const dst = path.resolve(here, "..", "public", "deployments.json");
if (fs.existsSync(src)) {
  fs.mkdirSync(path.dirname(dst), { recursive: true });
  fs.copyFileSync(src, dst);
  console.log("deployments.json оновлено");
} else if (fs.existsSync(dst)) {
  console.log("../deployments/localhost.json не знайдено, лишаємо наявний public/deployments.json");
} else {
  console.warn("Немає ні ../deployments/localhost.json, ні public/deployments.json");
}
