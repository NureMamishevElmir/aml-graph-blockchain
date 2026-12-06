// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {OracleManaged} from "./OracleManaged.sol";
import {IAuditLog} from "./interfaces/IAuditLog.sol";
import {ICaseManager} from "./interfaces/ICaseManager.sol";
import {IEntityRegistry} from "./interfaces/IEntityRegistry.sol";
import {Actions} from "./Actions.sol";

/// @title EntityRegistry
/// @notice Реєстр підозрілих сутностей (позначок моделі) і доказів по справах.
/// @dev У ланцюгу лише хеші: хеш транзакції, хеш ваг моделі, хеш вхідних даних, хеш файлу доказу.
///      Самі файли лежать в IPFS, а їхній CID іде тільки в подію EvidenceAdded (економія газу).
contract EntityRegistry is OracleManaged, IEntityRegistry {
    /// @notice Максимум доказів на одну справу (захист від безмежного росту сховища).
    uint8 public constant MAX_EVIDENCE = 50;

    /// @notice Позначка в сховищі: 2 слоти. Версію моделі зберігаємо коротким номером (4 байти) замість хеша.
    struct StoredFlag {
        uint16 scoreBp; // ймовірність «незаконна» у базисних пунктах (0..10000)
        uint32 modelId; // номер версії моделі в AuditLog
        uint64 step; // часовий крок набору даних
        uint64 flaggedAt; // час запису
        bool exists;
        bytes32 inputHash; // хеш вхідних даних, на яких модель ухвалила рішення
    }

    /// @notice Позначка в тому вигляді, в якому її читають зовні (з розгорнутим хешем моделі).
    struct Flag {
        uint16 scoreBp;
        uint64 step;
        uint64 flaggedAt;
        bool exists;
        bytes32 modelHash;
        bytes32 inputHash;
    }

    /// @notice Доказ по справі. CID файлу в події, у сховищі лише хеш.
    struct Evidence {
        bytes32 contentHash; // SHA-256 файлу
        address author; // аналітик
        uint64 addedAt;
    }

    /// @notice Журнал аудиту і реєстр моделей.
    IAuditLog public immutable audit;
    /// @notice Менеджер справ (задається один раз після розгортання).
    ICaseManager public caseManager;

    mapping(bytes32 txHash => StoredFlag) private _flags;
    mapping(uint256 caseId => Evidence[]) private _evidence;
    /// @notice Кількість позначок.
    uint256 public flagCount;

    /// @notice Оракул позначив транзакцію.
    event EntityFlagged(bytes32 indexed txHash, uint16 scoreBp, bytes32 indexed modelHash, uint64 step, bytes32 inputHash);
    /// @notice До справи додано доказ.
    event EvidenceAdded(uint256 indexed caseId, string cid, bytes32 contentHash, address indexed author);
    /// @notice Підключено менеджер справ.
    event CaseManagerSet(address indexed caseManager);

    /// @notice Транзакція вже позначена.
    error AlreadyFlagged(bytes32 txHash);
    /// @notice Версія моделі не зареєстрована.
    error UnknownModel(bytes32 modelHash);
    /// @notice Версія моделі вимкнена.
    error ModelNotActive(bytes32 modelHash);
    /// @notice Оцінка більша за 10000 базисних пунктів.
    error ScoreOutOfRange(uint16 scoreBp);
    /// @notice Нульовий хеш або порожній CID.
    error EmptyValue();
    /// @notice Відправник не призначений на справу.
    error NotAssignee(address caller);
    /// @notice Справа не в стані InProgress.
    error CaseNotInProgress(uint256 caseId);
    /// @notice Досягнуто ліміту доказів на справу.
    error TooManyEvidence(uint256 caseId);
    /// @notice Менеджер справ уже задано або адреса нульова.
    error CaseManagerAlreadySet();

    /// @param admin Адміністратор (DEFAULT_ADMIN_ROLE).
    /// @param auditLog Контракт AuditLog.
    constructor(address admin, IAuditLog auditLog) {
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        audit = auditLog;
    }

    /// @notice Підключає CaseManager (один раз).
    /// @param manager Адреса CaseManager.
    function setCaseManager(ICaseManager manager) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (address(caseManager) != address(0) || address(manager) == address(0)) revert CaseManagerAlreadySet();
        caseManager = manager;
        emit CaseManagerSet(address(manager));
    }

    /// @notice Позначає транзакцію як підозрілу. Зберігає результат моделі, версію моделі і хеш вхідних даних,
    ///         щоб згодом довести, яка версія і на яких даних ухвалила рішення.
    /// @param txHash Ідентифікатор транзакції (хеш).
    /// @param scoreBp Оцінка ризику, базисні пункти.
    /// @param modelHash Хеш ваг зареєстрованої чинної версії моделі.
    /// @param step Часовий крок.
    /// @param inputHash Хеш вхідних даних моделі.
    function flagEntity(bytes32 txHash, uint16 scoreBp, bytes32 modelHash, uint64 step, bytes32 inputHash)
        external
        onlyRole(ORACLE_ROLE)
        whenNotPaused
    {
        if (txHash == bytes32(0) || inputHash == bytes32(0)) revert EmptyValue();
        if (scoreBp > 10_000) revert ScoreOutOfRange(scoreBp);
        (uint32 modelId, bool active) = audit.modelStatus(modelHash);
        if (modelId == 0) revert UnknownModel(modelHash);
        if (!active) revert ModelNotActive(modelHash);
        if (_flags[txHash].exists) revert AlreadyFlagged(txHash);

        _flags[txHash] = StoredFlag({
            scoreBp: scoreBp,
            modelId: modelId,
            step: step,
            flaggedAt: uint64(block.timestamp),
            exists: true,
            inputHash: inputHash
        });
        unchecked {
            ++flagCount;
        }

        emit EntityFlagged(txHash, scoreBp, modelHash, step, inputHash);
        audit.log(msg.sender, Actions.ENTITY_FLAGGED, uint256(txHash), modelHash);
    }

    /// @notice Додає доказ до справи. Дозволено лише аналітику, призначеному на справу, у стані InProgress.
    /// @param caseId Номер справи.
    /// @param cid CID файлу в IPFS (файл шифрується до завантаження).
    /// @param contentHash SHA-256 файлу.
    function addEvidence(uint256 caseId, string calldata cid, bytes32 contentHash) external whenNotPaused {
        (ICaseManager.Status status, address analyst, ) = caseManager.caseInfo(caseId);
        if (analyst != msg.sender) revert NotAssignee(msg.sender);
        if (status != ICaseManager.Status.InProgress) revert CaseNotInProgress(caseId);
        if (contentHash == bytes32(0) || bytes(cid).length == 0) revert EmptyValue();
        Evidence[] storage list = _evidence[caseId];
        if (list.length >= MAX_EVIDENCE) revert TooManyEvidence(caseId);

        list.push(Evidence({contentHash: contentHash, author: msg.sender, addedAt: uint64(block.timestamp)}));
        emit EvidenceAdded(caseId, cid, contentHash, msg.sender);
        audit.log(msg.sender, Actions.EVIDENCE_ADDED, caseId, contentHash);
    }

    /// @inheritdoc IEntityRegistry
    function isFlagged(bytes32 txHash) external view returns (bool) {
        return _flags[txHash].exists;
    }

    /// @inheritdoc IEntityRegistry
    function flagModelOf(bytes32 txHash) external view returns (bytes32) {
        return audit.modelHashOf(_flags[txHash].modelId);
    }

    /// @notice Позначка за хешем транзакції (порожня, якщо немає).
    /// @param txHash Хеш транзакції.
    function getFlag(bytes32 txHash) external view returns (Flag memory) {
        StoredFlag memory f = _flags[txHash];
        return Flag({
            scoreBp: f.scoreBp,
            step: f.step,
            flaggedAt: f.flaggedAt,
            exists: f.exists,
            modelHash: f.exists ? audit.modelHashOf(f.modelId) : bytes32(0),
            inputHash: f.inputHash
        });
    }

    /// @notice Кількість доказів у справі.
    /// @param caseId Номер справи.
    function evidenceCount(uint256 caseId) external view returns (uint256) {
        return _evidence[caseId].length;
    }

    /// @notice Доказ за номером у справі.
    /// @param caseId Номер справи.
    /// @param index Індекс (з нуля).
    function evidenceAt(uint256 caseId, uint256 index) external view returns (Evidence memory) {
        return _evidence[caseId][index];
    }

    /// @notice Чи збігається хеш файлу з хешем доказу під номером index. Для перевірки цілісності.
    /// @param caseId Номер справи.
    /// @param index Індекс доказу.
    /// @param fileHash SHA-256, обчислений з отриманого файлу.
    function verifyEvidence(uint256 caseId, uint256 index, bytes32 fileHash) external view returns (bool) {
        return _evidence[caseId][index].contentHash == fileHash;
    }
}
