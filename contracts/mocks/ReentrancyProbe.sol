// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

/// @notice Інтерфейс для тестового контракту.
interface IFlag {
    function flagEntity(bytes32, uint16, bytes32, uint64, bytes32) external;
}

/// @notice Тестовий контракт: імітує сторонній контракт, що намагається викликати систему.
contract ReentrancyProbe {
    IFlag public target;

    constructor(IFlag t) {
        target = t;
    }

    function attack() external {
        target.flagEntity(bytes32(uint256(1)), 1, bytes32(uint256(2)), 1, bytes32(uint256(3)));
    }
}
