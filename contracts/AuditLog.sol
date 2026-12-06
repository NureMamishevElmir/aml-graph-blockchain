// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {IAuditLog} from "./interfaces/IAuditLog.sol";

/// @title AuditLog
/// @notice Незмінний журнал дій системи і реєстр версій ML-моделі.
/// @dev Журнал ведеться подіями (ActionLogged): запис події в рази дешевший за слот сховища і так
///      само незмінний. У сховищі лежить лише реєстр моделей, бо його читають інші контракти.
contract AuditLog is AccessControl, IAuditLog {
    /// @notice Роль контрактів, яким дозволено писати в журнал (видається під час розгортання).
    bytes32 public constant WRITER_ROLE = keccak256("WRITER_ROLE");

    /// @notice Версія моделі в реєстрі.
    struct Model {
        uint64 registeredAt; // час реєстрації
        uint16 f1Bp; // F1 на тесті в базисних пунктах (0..10000)
        bool exists; // чи зареєстрована
        bool active; // чи чинна
        uint32 id; // короткий номер версії (1, 2, …): позначки зберігають його замість 32-байтового хеша
        string uri; // де лежать ваги (ipfs://… або https://…)
    }

    mapping(bytes32 modelHash => Model) private _models;
    /// @notice Хеш ваг за номером версії.
    mapping(uint32 id => bytes32 modelHash) public modelHashOf;
    /// @notice Кількість записів у журналі (лічильник, не індекс).
    uint256 public logCount;
    /// @notice Кількість зареєстрованих версій моделі.
    uint256 public modelCount;

    /// @notice Дію записано в журнал.
    event ActionLogged(address indexed actor, bytes32 indexed action, uint256 indexed ref, bytes32 dataHash, uint256 timestamp);
    /// @notice Зареєстровано версію моделі.
    event ModelRegistered(bytes32 indexed modelHash, string uri, uint16 f1Bp);
    /// @notice Версію моделі вимкнено.
    event ModelDeactivated(bytes32 indexed modelHash);

    /// @notice Версія моделі вже зареєстрована.
    error ModelExists(bytes32 modelHash);
    /// @notice Версія моделі не зареєстрована.
    error UnknownModel(bytes32 modelHash);
    /// @notice F1 поза діапазоном 0..10000 або нульовий хеш.
    error InvalidModel();

    /// @param admin Адміністратор (DEFAULT_ADMIN_ROLE).
    constructor(address admin) {
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
    }

    /// @notice Реєструє версію моделі: хеш SHA-256 файлу ваг, адреса ваг і заявлена якість.
    /// @param modelHash Хеш файлу ваг.
    /// @param uri Адреса ваг у зовнішньому сховищі.
    /// @param f1Bp F1 класу «незаконні» на тесті в базисних пунктах.
    function registerModel(bytes32 modelHash, string calldata uri, uint16 f1Bp) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (modelHash == bytes32(0) || f1Bp > 10_000) revert InvalidModel();
        if (_models[modelHash].exists) revert ModelExists(modelHash);
        uint32 id;
        unchecked {
            id = uint32(++modelCount);
        }
        _models[modelHash] = Model({
            registeredAt: uint64(block.timestamp),
            f1Bp: f1Bp,
            exists: true,
            active: true,
            id: id,
            uri: uri
        });
        modelHashOf[id] = modelHash;
        emit ModelRegistered(modelHash, uri, f1Bp);
    }

    /// @notice Вимикає версію моделі: оракул більше не може писати від її імені. Запис лишається для аудиту.
    /// @param modelHash Хеш версії моделі.
    function deactivateModel(bytes32 modelHash) external onlyRole(DEFAULT_ADMIN_ROLE) {
        Model storage m = _models[modelHash];
        if (!m.exists) revert UnknownModel(modelHash);
        m.active = false;
        emit ModelDeactivated(modelHash);
    }

    /// @inheritdoc IAuditLog
    function log(address actor, bytes32 action, uint256 ref, bytes32 dataHash) external onlyRole(WRITER_ROLE) {
        unchecked {
            ++logCount;
        }
        emit ActionLogged(actor, action, ref, dataHash, block.timestamp);
    }

    /// @inheritdoc IAuditLog
    function modelStatus(bytes32 modelHash) external view returns (uint32 id, bool active) {
        Model storage m = _models[modelHash];
        return (m.id, m.active);
    }

    /// @inheritdoc IAuditLog
    function isActiveModel(bytes32 modelHash) external view returns (bool) {
        return _models[modelHash].active;
    }

    /// @inheritdoc IAuditLog
    function isKnownModel(bytes32 modelHash) external view returns (bool) {
        return _models[modelHash].exists;
    }

    /// @notice Повний запис про версію моделі.
    /// @param modelHash Хеш версії моделі.
    function getModel(bytes32 modelHash) external view returns (Model memory) {
        Model memory m = _models[modelHash];
        if (!m.exists) revert UnknownModel(modelHash);
        return m;
    }
}
