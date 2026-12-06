// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

/// @title IEntityRegistry
/// @notice Частина EntityRegistry, потрібна менеджеру справ.
interface IEntityRegistry {
    /// @notice Чи позначена транзакція оракулом як підозріла.
    function isFlagged(bytes32 txHash) external view returns (bool);

    /// @notice Хеш версії моделі, що поставила позначку.
    function flagModelOf(bytes32 txHash) external view returns (bytes32);
}
