// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

/// @title NaiveRegistry
/// @notice Початкова («наївна») версія реєстру позначок і доказів. Потрібна лише для вимірювання
///         газу до оптимізацій; у систему не розгортається і з покриття виключена.
/// @dev Відмінності від EntityRegistry: поля структур uint256 без пакування, CID зберігається
///      у сховищі, помилки – рядки require, лічильник читається повторно.
contract NaiveRegistry {
    struct Flag {
        uint256 scoreBp;
        uint256 step;
        uint256 flaggedAt;
        bool exists;
        bytes32 modelHash;
        bytes32 inputHash;
    }

    struct Evidence {
        string cid;
        bytes32 contentHash;
        address author;
        uint256 addedAt;
    }

    mapping(bytes32 => Flag) public flags;
    mapping(uint256 => Evidence[]) public evidence;
    mapping(address => bool) public oracle;
    uint256 public flagCount;

    event EntityFlagged(bytes32 txHash, uint256 scoreBp, bytes32 modelHash, uint256 step, bytes32 inputHash);
    event EvidenceAdded(uint256 caseId, string cid, bytes32 contentHash, address author);

    constructor() {
        oracle[msg.sender] = true;
    }

    function flagEntity(bytes32 txHash, uint256 scoreBp, bytes32 modelHash, uint256 step, bytes32 inputHash) external {
        require(oracle[msg.sender], "not oracle");
        require(scoreBp <= 10000, "score out of range");
        require(!flags[txHash].exists, "already flagged");
        flags[txHash] = Flag(scoreBp, step, block.timestamp, true, modelHash, inputHash);
        flagCount = flagCount + 1;
        emit EntityFlagged(txHash, scoreBp, modelHash, step, inputHash);
    }

    function addEvidence(uint256 caseId, string calldata cid, bytes32 contentHash) external {
        require(bytes(cid).length > 0, "empty cid");
        evidence[caseId].push(Evidence(cid, contentHash, msg.sender, block.timestamp));
        emit EvidenceAdded(caseId, cid, contentHash, msg.sender);
    }
}
