import { HardhatUserConfig } from "hardhat/config";
import "@nomicfoundation/hardhat-toolbox";
import "hardhat-gas-reporter";
import * as dotenv from "dotenv";

dotenv.config();

const SEPOLIA_RPC_URL = process.env.SEPOLIA_RPC_URL ?? "";
const DEPLOYER_PRIVATE_KEY = process.env.DEPLOYER_PRIVATE_KEY ?? "";
const ETHERSCAN_API_KEY = process.env.ETHERSCAN_API_KEY ?? "";

const config: HardhatUserConfig = {
  solidity: {
    version: "0.8.28",
    settings: {
      optimizer: { enabled: true, runs: 200 },
      evmVersion: "cancun",
    },
  },
  networks: {
    hardhat: {
      chainId: 31337,
      // MINING_INTERVAL_MS=2000: блоки кожні 2 с (імітація тестової мережі для експериментів із затримкою)
      ...(process.env.MINING_INTERVAL_MS
        ? { mining: { auto: false, interval: Number(process.env.MINING_INTERVAL_MS) } }
        : {}),
    },
    localhost: { url: process.env.RPC_URL ?? "http://127.0.0.1:8545", chainId: 31337 },
    ...(SEPOLIA_RPC_URL && DEPLOYER_PRIVATE_KEY
      ? { sepolia: { url: SEPOLIA_RPC_URL, accounts: [DEPLOYER_PRIVATE_KEY], chainId: 11155111 } }
      : {}),
  },
  etherscan: { apiKey: ETHERSCAN_API_KEY },
  gasReporter: {
    enabled: process.env.REPORT_GAS === "1",
    currency: "USD",
    L1: "ethereum",
    offline: true,
    excludeContracts: ["NaiveRegistry"],
    outputJSON: true,
    outputJSONFile: "docs/gas-report.json",
    includeIntrinsicGas: true,
  },
  paths: { sources: "./contracts", tests: "./test", cache: "./cache", artifacts: "./artifacts" },
};

export default config;
