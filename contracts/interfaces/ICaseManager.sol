// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

/// @title ICaseManager
/// @notice Частина CaseManager, потрібна реєстру доказів.
interface ICaseManager {
    /// @notice Стани справи (скінченний автомат).
    enum Status {
        None,
        Opened,
        InProgress,
        Escalated,
        Confirmed,
        Dismissed
    }

    /// @notice Стан справи, призначений аналітик і хеш транзакції.
    function caseInfo(uint256 caseId) external view returns (Status status, address analyst, bytes32 txHash);
}
