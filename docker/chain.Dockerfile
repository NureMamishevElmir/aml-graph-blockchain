# Вузол Hardhat і одноразове розгортання контрактів (сервіси chain та deploy).
# Збірка з кореня репозиторію: docker build -f docker/chain.Dockerfile -t aml-chain .
FROM node:24-slim

WORKDIR /app
COPY package.json package-lock.json .npmrc ./
RUN npm ci

COPY hardhat.config.ts tsconfig.json ./
COPY contracts ./contracts
COPY scripts ./scripts
COPY docker/hardhat.itest.config.ts ./docker/hardhat.itest.config.ts
RUN npx hardhat compile

EXPOSE 8545
CMD ["npx", "hardhat", "node", "--hostname", "0.0.0.0", "--port", "8545"]
