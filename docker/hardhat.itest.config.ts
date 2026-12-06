/**
 * Конфігурація для інтеграційних тестів і docker: та сама, що hardhat.config.ts, але мережа
 * "itest" дивиться на вузол за адресою HARDHAT_URL (за замовчуванням http://127.0.0.1:8546),
 * а результати розгортання пишуться в deployments/itest.json (не чіпаючи localhost.json).
 * Мережа "docker" — те саме для docker compose (вузол за адресою http://chain:8545).
 *   npx hardhat --config docker/hardhat.itest.config.ts run scripts/deploy.ts --network itest
 */
import * as path from "path";
import base from "../hardhat.config";

const root = path.resolve(__dirname, "..");
const config = {
  ...base,
  networks: {
    ...base.networks,
    itest: { url: process.env.HARDHAT_URL ?? "http://127.0.0.1:8546", chainId: 31337 },
    docker: { url: process.env.HARDHAT_URL ?? "http://chain:8545", chainId: 31337 },
  },
  paths: { root, sources: "./contracts", tests: "./test", cache: "./cache", artifacts: "./artifacts" },
};
export default config;
