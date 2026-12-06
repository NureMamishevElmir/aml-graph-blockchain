// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

/// @title IAuditLog
/// @notice Мінімальний інтерфейс журналу аудиту для контрактів-письменників.
interface IAuditLog {
    /// @notice Записує дію в журнал (подія ActionLogged).
    function log(address actor, bytes32 action, uint256 ref, bytes32 dataHash) external;

    /// @notice Номер версії моделі (0, якщо не зареєстрована) і чи вона чинна: один виклик замість двох.
    function modelStatus(bytes32 modelHash) external view returns (uint32 id, bool active);

    /// @notice Хеш ваг за номером версії.
    function modelHashOf(uint32 id) external view returns (bytes32);

    /// @notice Чи зареєстрована і чинна версія моделі.
    function isActiveModel(bytes32 modelHash) external view returns (bool);

    /// @notice Чи зареєстрована версія моделі (чинна або вже вимкнена).
    function isKnownModel(bytes32 modelHash) external view returns (bool);
}
