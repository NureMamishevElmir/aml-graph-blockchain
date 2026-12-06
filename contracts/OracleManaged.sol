// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";

/// @title OracleManaged
/// @notice Спільна основа контрактів, якими керує оракул: роль ORACLE, аварійна зупинка і
///         процедура заміни адреси оракула.
abstract contract OracleManaged is AccessControl, Pausable {
    /// @notice Роль сервісу-оракула (єдиний, хто записує рішення моделі).
    bytes32 public constant ORACLE_ROLE = keccak256("ORACLE_ROLE");

    /// @notice Адресу оракула замінено.
    event OracleReplaced(address indexed oldOracle, address indexed newOracle);

    /// @notice Новий оракул дорівнює нульовій адресі або вже має роль.
    error InvalidOracle(address oracle);
    /// @notice Старий оракул не має ролі ORACLE.
    error NotAnOracle(address oracle);

    /// @notice Зупиняє зміну стану (аварійна зупинка). Лише DEFAULT_ADMIN.
    function pause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _pause();
    }

    /// @notice Знімає аварійну зупинку. Лише DEFAULT_ADMIN.
    function unpause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _unpause();
    }

    /// @notice Атомарно передає роль оракула від старої адреси до нової (наприклад, після витоку ключа).
    /// @dev Працює і на паузі: саме так оракула замінюють після аварійної зупинки.
    /// @param oldOracle Адреса, з якої знімається роль.
    /// @param newOracle Адреса, якій видається роль.
    function replaceOracle(address oldOracle, address newOracle) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (!hasRole(ORACLE_ROLE, oldOracle)) revert NotAnOracle(oldOracle);
        if (newOracle == address(0) || hasRole(ORACLE_ROLE, newOracle)) revert InvalidOracle(newOracle);
        _revokeRole(ORACLE_ROLE, oldOracle);
        _grantRole(ORACLE_ROLE, newOracle);
        emit OracleReplaced(oldOracle, newOracle);
    }
}
