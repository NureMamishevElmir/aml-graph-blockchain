// Копіює ABI контрактів у каталоги, де їх читають оракул, API та інтерфейс.
const fs = require("fs");
const path = require("path");
const root = path.resolve(__dirname, "..");
const names = { AuditLog: "AuditLog.sol", EntityRegistry: "EntityRegistry.sol", CaseManager: "CaseManager.sol" };
const targets = ["frontend/src/abi", "api/abi"];
for (const t of targets) fs.mkdirSync(path.join(root, t), { recursive: true });
for (const [name, file] of Object.entries(names)) {
  const art = JSON.parse(fs.readFileSync(path.join(root, "artifacts/contracts", file, name + ".json"), "utf8"));
  for (const t of targets) fs.writeFileSync(path.join(root, t, name + ".json"), JSON.stringify(art.abi, null, 2));
}
console.log("ABI exported to", targets.join(", "));
