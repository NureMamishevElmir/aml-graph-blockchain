import * as fs from "fs";
import * as path from "path";
import { ethers, network } from "hardhat";

export const ROOT = path.resolve(__dirname, "..", "..");
export const DEPLOY_DIR = path.join(ROOT, "deployments");
export const SLA_DEFAULT = 14 * 24 * 3600;

export interface Deployment {
  network: string;
  chainId: number;
  deployer: string;
  AuditLog: string;
  EntityRegistry: string;
  CaseManager: string;
  blocks: { AuditLog: number; EntityRegistry: number; CaseManager: number };
  gas: Record<string, string>;
}

export const sha256Hex = (data: Uint8Array | Buffer | string) =>
  ethers.sha256(typeof data === "string" ? ethers.toUtf8Bytes(data) : data);

/** Хеш ідентифікатора транзакції Elliptic (txId) у bytes32: keccak256 від десяткового рядка. */
export const txIdToBytes32 = (txId: string | number) => ethers.keccak256(ethers.toUtf8Bytes(String(txId)));

export function deploymentPath(net = network.name) {
  return path.join(DEPLOY_DIR, `${net}.json`);
}

export function readDeployment(net = network.name): Deployment | undefined {
  const p = deploymentPath(net);
  return fs.existsSync(p) ? JSON.parse(fs.readFileSync(p, "utf8")) : undefined;
}

export function writeDeployment(d: Deployment) {
  fs.mkdirSync(DEPLOY_DIR, { recursive: true });
  fs.writeFileSync(deploymentPath(d.network), JSON.stringify(d, null, 2));
}

/** Розгортає три контракти, зв'язує їх і видає службові ролі. Ролі користувачів видає seed. */
export async function deployAll(admin?: string, sla = SLA_DEFAULT) {
  const [deployer] = await ethers.getSigners();
  const adminAddr = admin ?? deployer.address;
  const gas: Record<string, string> = {};
  const blocks: Record<string, number> = {};

  const deploy = async (name: string, ...args: unknown[]) => {
    const c = await (await ethers.getContractFactory(name)).deploy(...args);
    const r = await c.deploymentTransaction()!.wait();
    gas[name] = r!.gasUsed.toString();
    blocks[name] = r!.blockNumber;
    return c;
  };
  const wait = async (tx: Promise<any>, label: string) => {
    const r = await (await tx).wait();
    gas[label] = r.gasUsed.toString();
  };

  const audit = await deploy("AuditLog", adminAddr);
  const registry = await deploy("EntityRegistry", adminAddr, await audit.getAddress());
  const cases = await deploy("CaseManager", adminAddr, await registry.getAddress(), await audit.getAddress(), sla);

  await wait(registry.setCaseManager(await cases.getAddress()), "setCaseManager");
  const WRITER = await audit.WRITER_ROLE();
  await wait(audit.grantRole(WRITER, await registry.getAddress()), "grantWriter(EntityRegistry)");
  await wait(audit.grantRole(WRITER, await cases.getAddress()), "grantWriter(CaseManager)");

  const net = await ethers.provider.getNetwork();
  const dep: Deployment = {
    network: network.name,
    chainId: Number(net.chainId),
    deployer: deployer.address,
    AuditLog: await audit.getAddress(),
    EntityRegistry: await registry.getAddress(),
    CaseManager: await cases.getAddress(),
    blocks: blocks as Deployment["blocks"],
    gas,
  };
  return { dep, audit, registry, cases };
}

export async function attach(dep: Deployment) {
  return {
    audit: await ethers.getContractAt("AuditLog", dep.AuditLog),
    registry: await ethers.getContractAt("EntityRegistry", dep.EntityRegistry),
    cases: await ethers.getContractAt("CaseManager", dep.CaseManager),
  };
}

export async function loadOrDeploy() {
  const existing = network.name === "hardhat" ? undefined : readDeployment();
  if (existing) return { dep: existing, ...(await attach(existing)), fresh: false };
  const r = await deployAll();
  if (network.name !== "hardhat") writeDeployment(r.dep);
  return { ...r, fresh: true };
}
