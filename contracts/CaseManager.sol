// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {OracleManaged} from "./OracleManaged.sol";
import {IAuditLog} from "./interfaces/IAuditLog.sol";
import {ICaseManager} from "./interfaces/ICaseManager.sol";
import {IEntityRegistry} from "./interfaces/IEntityRegistry.sol";
import {Actions} from "./Actions.sol";

/// @title CaseManager
/// @notice Справи розслідувань як скінченний автомат.
/// @dev Дозволені переходи: Opened→InProgress (assign), InProgress→Escalated (escalate),
///      Escalated→InProgress (returnForRework), Escalated→Confirmed/Dismissed (close).
///      Усе інше відхиляється помилкою InvalidTransition. Confirmed і Dismissed кінцеві.
contract CaseManager is OracleManaged, ICaseManager {
    /// @notice Роль аналітика.
    bytes32 public constant ANALYST_ROLE = keccak256("ANALYST_ROLE");
    /// @notice Роль керівника (комплаєнс-офіцера).
    bytes32 public constant SUPERVISOR_ROLE = keccak256("SUPERVISOR_ROLE");
    /// @notice Мінімальний допустимий строк на справу.
    uint64 public constant MIN_SLA = 1 hours;
    /// @notice Максимальний допустимий строк на справу.
    uint64 public constant MAX_SLA = 90 days;

    /// @notice Справа. Поля впаковані: слот 0 – txHash; слот 1 – analyst, openedAt, assignedAt, status; слот 2 – conclusionHash.
    struct Case {
        bytes32 txHash;
        address analyst;
        uint40 openedAt;
        uint40 assignedAt;
        Status status;
        bytes32 conclusionHash;
    }

    /// @notice Реєстр позначок.
    IEntityRegistry public immutable registry;
    /// @notice Журнал аудиту.
    IAuditLog public immutable audit;
    /// @notice Строк на справу в секундах: після нього керівник може замінити аналітика.
    uint64 public slaSeconds;
    /// @notice Кількість справ (id починаються з 1).
    uint256 public caseCount;

    mapping(uint256 caseId => Case) private _cases;
    mapping(bytes32 txHash => uint256 caseId) private _caseOfTx;

    /// @notice Відкрито справу.
    event CaseOpened(uint256 indexed caseId, bytes32 indexed txHash);
    /// @notice Справу призначено аналітику.
    event CaseAssigned(uint256 indexed caseId, address indexed analyst);
    /// @notice Аналітика замінено.
    event CaseReassigned(uint256 indexed caseId, address indexed oldAnalyst, address indexed newAnalyst);
    /// @notice Справу передано керівнику.
    event CaseEscalated(uint256 indexed caseId, bytes32 conclusionHash);
    /// @notice Справу повернено на доопрацювання.
    event CaseReturned(uint256 indexed caseId);
    /// @notice Справу закрито.
    event CaseClosed(uint256 indexed caseId, bool confirmed);
    /// @notice Змінено строк на справу.
    event SlaChanged(uint64 slaSeconds);

    /// @notice Транзакція не позначена оракулом.
    error NotFlagged(bytes32 txHash);
    /// @notice На цю транзакцію справа вже відкривалась.
    error CaseAlreadyOpen(bytes32 txHash, uint256 caseId);
    /// @notice Такої справи немає.
    error UnknownCase(uint256 caseId);
    /// @notice Перехід станів не дозволено.
    error InvalidTransition(Status from, Status to);
    /// @notice Адреса не має ролі аналітика.
    error NotAnalyst(address account);
    /// @notice Відправник не призначений на справу.
    error NotAssignee(address caller);
    /// @notice Керівник не може закрити справу, у якій сам призначений аналітиком.
    error ConflictOfInterest(address caller);
    /// @notice Строк ще не вийшов і аналітик досі має роль.
    error NotOverdue(uint256 caseId);
    /// @notice Порожній висновок.
    error EmptyValue();
    /// @notice Строк поза допустимими межами.
    error InvalidSla(uint64 slaSeconds);

    /// @param admin Адміністратор.
    /// @param registry_ Реєстр позначок.
    /// @param audit_ Журнал аудиту.
    /// @param sla Строк на справу, секунди.
    constructor(address admin, IEntityRegistry registry_, IAuditLog audit_, uint64 sla) {
        if (sla < MIN_SLA || sla > MAX_SLA) revert InvalidSla(sla);
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        registry = registry_;
        audit = audit_;
        slaSeconds = sla;
    }

    /// @notice Змінює строк на справу.
    /// @param sla Новий строк, секунди (від MIN_SLA до MAX_SLA).
    function setSla(uint64 sla) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (sla < MIN_SLA || sla > MAX_SLA) revert InvalidSla(sla);
        slaSeconds = sla;
        emit SlaChanged(sla);
    }

    /// @notice Відкриває справу на позначену транзакцію (стан Opened). На одну транзакцію – одна справа.
    /// @param txHash Хеш транзакції, раніше позначеної в EntityRegistry.
    /// @return caseId Номер справи.
    function openCase(bytes32 txHash) external onlyRole(ORACLE_ROLE) whenNotPaused returns (uint256 caseId) {
        if (!registry.isFlagged(txHash)) revert NotFlagged(txHash);
        uint256 existing = _caseOfTx[txHash];
        if (existing != 0) revert CaseAlreadyOpen(txHash, existing);

        unchecked {
            caseId = ++caseCount;
        }
        _caseOfTx[txHash] = caseId;
        Case storage c = _cases[caseId];
        c.txHash = txHash;
        c.openedAt = uint40(block.timestamp);
        c.status = Status.Opened;

        emit CaseOpened(caseId, txHash);
        audit.log(msg.sender, Actions.CASE_OPENED, caseId, registry.flagModelOf(txHash));
    }

    /// @notice Призначає справу аналітику: Opened→InProgress.
    /// @param caseId Номер справи.
    /// @param analyst Адреса з роллю ANALYST_ROLE.
    function assign(uint256 caseId, address analyst) external onlyRole(SUPERVISOR_ROLE) whenNotPaused {
        Case storage c = _existing(caseId);
        if (c.status != Status.Opened) revert InvalidTransition(c.status, Status.InProgress);
        if (!hasRole(ANALYST_ROLE, analyst)) revert NotAnalyst(analyst);

        c.analyst = analyst;
        c.assignedAt = uint40(block.timestamp);
        c.status = Status.InProgress;

        emit CaseAssigned(caseId, analyst);
        audit.log(msg.sender, Actions.CASE_ASSIGNED, caseId, bytes32(uint256(uint160(analyst))));
    }

    /// @notice Замінює аналітика у справі InProgress, якщо строк вийшов або аналітик втратив роль.
    /// @param caseId Номер справи.
    /// @param newAnalyst Новий аналітик.
    function reassign(uint256 caseId, address newAnalyst) external onlyRole(SUPERVISOR_ROLE) whenNotPaused {
        Case storage c = _existing(caseId);
        if (c.status != Status.InProgress) revert InvalidTransition(c.status, Status.InProgress);
        if (!_isOverdue(c) && hasRole(ANALYST_ROLE, c.analyst)) revert NotOverdue(caseId);
        if (!hasRole(ANALYST_ROLE, newAnalyst)) revert NotAnalyst(newAnalyst);

        address old = c.analyst;
        c.analyst = newAnalyst;
        c.assignedAt = uint40(block.timestamp);

        emit CaseReassigned(caseId, old, newAnalyst);
        audit.log(msg.sender, Actions.CASE_REASSIGNED, caseId, bytes32(uint256(uint160(newAnalyst))));
    }

    /// @notice Передає справу керівнику з висновком: InProgress→Escalated.
    /// @param caseId Номер справи.
    /// @param conclusionHash Хеш висновку аналітика.
    function escalate(uint256 caseId, bytes32 conclusionHash) external whenNotPaused {
        Case storage c = _existing(caseId);
        if (c.analyst != msg.sender) revert NotAssignee(msg.sender);
        if (c.status != Status.InProgress) revert InvalidTransition(c.status, Status.Escalated);
        if (conclusionHash == bytes32(0)) revert EmptyValue();

        c.conclusionHash = conclusionHash;
        c.status = Status.Escalated;

        emit CaseEscalated(caseId, conclusionHash);
        audit.log(msg.sender, Actions.CASE_ESCALATED, caseId, conclusionHash);
    }

    /// @notice Повертає справу аналітику на доопрацювання: Escalated→InProgress (строк рахується заново).
    /// @param caseId Номер справи.
    function returnForRework(uint256 caseId) external onlyRole(SUPERVISOR_ROLE) whenNotPaused {
        Case storage c = _existing(caseId);
        if (c.status != Status.Escalated) revert InvalidTransition(c.status, Status.InProgress);

        c.status = Status.InProgress;
        c.assignedAt = uint40(block.timestamp);

        emit CaseReturned(caseId);
        audit.log(msg.sender, Actions.CASE_RETURNED, caseId, c.conclusionHash);
    }

    /// @notice Закриває справу: Escalated→Confirmed або Dismissed. Кінцеві стани незмінні.
    /// @param caseId Номер справи.
    /// @param confirmed true – підтверджено, false – хибна тривога.
    function close(uint256 caseId, bool confirmed) external onlyRole(SUPERVISOR_ROLE) whenNotPaused {
        Case storage c = _existing(caseId);
        Status target = confirmed ? Status.Confirmed : Status.Dismissed;
        if (c.status != Status.Escalated) revert InvalidTransition(c.status, target);
        if (c.analyst == msg.sender) revert ConflictOfInterest(msg.sender);

        c.status = target;

        emit CaseClosed(caseId, confirmed);
        audit.log(msg.sender, confirmed ? Actions.CASE_CONFIRMED : Actions.CASE_DISMISSED, caseId, c.conclusionHash);
    }

    /// @inheritdoc ICaseManager
    function caseInfo(uint256 caseId) external view returns (Status status, address analyst, bytes32 txHash) {
        Case storage c = _cases[caseId];
        return (c.status, c.analyst, c.txHash);
    }

    /// @notice Повні дані справи.
    /// @param caseId Номер справи.
    function getCase(uint256 caseId) external view returns (Case memory) {
        if (_cases[caseId].status == Status.None) revert UnknownCase(caseId);
        return _cases[caseId];
    }

    /// @notice Номер справи за хешем транзакції (0, якщо справи немає).
    /// @param txHash Хеш транзакції.
    function caseOfTx(bytes32 txHash) external view returns (uint256) {
        return _caseOfTx[txHash];
    }

    /// @notice Чи вийшов строк на справу InProgress.
    /// @param caseId Номер справи.
    function isOverdue(uint256 caseId) external view returns (bool) {
        Case storage c = _existing(caseId);
        return c.status == Status.InProgress && _isOverdue(c);
    }

    function _existing(uint256 caseId) private view returns (Case storage c) {
        c = _cases[caseId];
        if (c.status == Status.None) revert UnknownCase(caseId);
    }

    function _isOverdue(Case storage c) private view returns (bool) {
        return block.timestamp > uint256(c.assignedAt) + slaSeconds;
    }
}
