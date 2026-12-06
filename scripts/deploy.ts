/**
 * Розгортання трьох контрактів і видача службових ролей.
 *   npx hardhat run scripts/deploy.ts --network localhost
 *   npx hardhat run scripts/deploy.ts --network sepolia
 * Ролі ORACLE / SUPERVISOR / ANALYST видаються адресами зі змінних середовища
 * (ORACLE_ADDRESS, SUPERVISOR_ADDRESS, ANALYST_ADDRESSES через кому). На локальній мережі,
 * якщо змінні не задані, беруться перші акаунти Hardhat.
 */
import { ethers, network } from "hardhat";
import { deployAll, writeDeployment } from "./lib/common";

async function main() {
  const signers = await ethers.getSigners();
  const local = network.name === "hardhat" || network.name === "localhost";

  const oracle = process.env.ORACLE_ADDRESS || (local ? signers[1].address : "");
  const supervisor = process.env.SUPERVISOR_ADDRESS || (local ? signers[2].address : "");
  const analysts = (process.env.ANALYST_ADDRESSES || (local ? `${signers[3].address},${signers[4].address}` : ""))
    .split(",").map((s) => s.trim()).filter(Boolean);

  const { dep, audit, registry, cases } = await deployAll();
  console.log(`Мережа: ${dep.network} (chainId ${dep.chainId}), розгортає ${dep.deployer}`);

  const grant = async (c: any, role: string, who: string, label: string) => {
    const r = await (await c.grantRole(await c[role](), who)).wait();
    dep.gas[label] = r.gasUsed.toString();
  };
  if (oracle) {
    await grant(registry, "ORACLE_ROLE", oracle, "grantOracle(EntityRegistry)");
    await grant(cases, "ORACLE_ROLE", oracle, "grantOracle(CaseManager)");
  }
  if (supervisor) await grant(cases, "SUPERVISOR_ROLE", supervisor, "grantSupervisor");
  for (const [i, a] of analysts.entries()) await grant(cases, "ANALYST_ROLE", a, `grantAnalyst#${i + 1}`);

  writeDeployment(dep);
  console.log("AuditLog       :", dep.AuditLog);
  console.log("EntityRegistry :", dep.EntityRegistry);
  console.log("CaseManager    :", dep.CaseManager);
  console.log("Збережено deployments/" + dep.network + ".json");
  void audit;
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
