// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

/// @title Actions
/// @notice Ідентифікатори дій для журналу аудиту (keccak256 від назви дії).
library Actions {
    bytes32 internal constant ENTITY_FLAGGED = keccak256("ENTITY_FLAGGED");
    bytes32 internal constant CASE_OPENED = keccak256("CASE_OPENED");
    bytes32 internal constant CASE_ASSIGNED = keccak256("CASE_ASSIGNED");
    bytes32 internal constant CASE_REASSIGNED = keccak256("CASE_REASSIGNED");
    bytes32 internal constant EVIDENCE_ADDED = keccak256("EVIDENCE_ADDED");
    bytes32 internal constant CASE_ESCALATED = keccak256("CASE_ESCALATED");
    bytes32 internal constant CASE_RETURNED = keccak256("CASE_RETURNED");
    bytes32 internal constant CASE_CONFIRMED = keccak256("CASE_CONFIRMED");
    bytes32 internal constant CASE_DISMISSED = keccak256("CASE_DISMISSED");
}
