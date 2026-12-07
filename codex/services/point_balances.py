"""Point Balance settings, earned totals, and spending transactions."""

import math
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from codex.services.points import eastern_timestamp, resolve_entry_project_id
from codex.services.projects import list_projects
from codex.services.users import list_users
from codex.storage.csv_store import (
    POINTS_LOG_COLUMNS,
    TASK_OUTCOMES_COLUMNS,
    read_csv_rows,
)
from codex.storage.json_store import read_json, update_json


class PointBalanceError(ValueError):
    """Raised when a Point Balance setting or transaction is invalid."""


def _document_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / "point-balances.json"


def get_point_balances_document(data_dir: str | Path) -> dict[str, Any]:
    return read_json(_document_path(data_dir))


def is_point_balance_user_enabled(
    document: dict[str, Any],
    user_id: str | None,
) -> bool:
    if not document.get("enabled") or not user_id:
        return False
    return (
        document.get("user_scope") == "all"
        or user_id in document.get("user_ids", [])
    )


def list_point_balance_projects(data_dir: str | Path) -> list[dict[str, Any]]:
    projects: dict[str, dict[str, Any]] = {}
    for user in list_users(data_dir):
        for project in list_projects(data_dir, user["id"]):
            projects[project["id"]] = project
    return sorted(
        projects.values(),
        key=lambda project: (
            not project.get("is_default", False),
            project["name"].casefold(),
        ),
    )


def _enabled_user_ids(
    document: dict[str, Any],
    users: list[dict[str, Any]],
) -> list[str]:
    if document["user_scope"] == "all":
        return [user["id"] for user in users]
    enabled = set(document["user_ids"])
    return [user["id"] for user in users if user["id"] in enabled]


def _latest_active_rows(
    rows: list[dict[str, str]],
) -> list[dict[str, str]]:
    latest: dict[str, dict[str, str]] = {}
    for row in rows:
        latest[row["entry_id"]] = row
    return [row for row in latest.values() if row["action"] != "delete"]


def _row_points(row: dict[str, str]) -> float:
    try:
        amount = float(row.get("points", ""))
    except (TypeError, ValueError) as error:
        raise PointBalanceError("A points log entry has an invalid point value") from error
    if not math.isfinite(amount) or amount < 0:
        raise PointBalanceError("A points log entry has an invalid point value")
    return amount


def _earned_points_by_user(
    data_dir: str | Path,
    document: dict[str, Any],
) -> dict[str, float]:
    users = list_users(data_dir)
    included_users = set(_enabled_user_ids(document, users))
    totals = {user_id: 0.0 for user_id in included_users}
    selected_projects = set(document["project_ids"])

    sources = (
        (
            _latest_active_rows(
                read_csv_rows(Path(data_dir) / "points-log.csv", POINTS_LOG_COLUMNS)
            ),
            False,
        ),
        (
            _latest_active_rows(
                read_csv_rows(
                    Path(data_dir) / "task-outcomes.csv",
                    TASK_OUTCOMES_COLUMNS,
                )
            ),
            True,
        ),
    )
    for rows, outcomes in sources:
        for row in rows:
            user_id = row["user_id"]
            if user_id not in included_users:
                continue
            if outcomes and row.get("outcome") != "completed":
                continue
            if document["project_scope"] == "selected":
                project_id = resolve_entry_project_id(data_dir, user_id, row)
                if project_id not in selected_projects:
                    continue
            totals[user_id] += _row_points(row)
    return totals


def _transaction_delta(transaction: dict[str, Any]) -> float:
    amount = float(transaction["amount"])
    return amount if transaction["type"] == "manual_add" else -amount


def _balances(
    data_dir: str | Path,
    document: dict[str, Any],
) -> dict[str, float]:
    earned = _earned_points_by_user(data_dir, document)
    return _balances_from_earned(document, earned)


def _balances_from_earned(
    document: dict[str, Any],
    earned: dict[str, float],
) -> dict[str, float]:
    transactions = document["transactions"]
    if document["balance_mode"] == "combined":
        return {
            "shared": sum(earned.values())
            + sum(_transaction_delta(transaction) for transaction in transactions)
        }

    return {
        user_id: points
        + sum(
            _transaction_delta(transaction)
            for transaction in transactions
            if transaction["user_id"] == user_id
        )
        for user_id, points in earned.items()
    }


def point_balance_overview(
    data_dir: str | Path,
    active_user_id: str,
) -> dict[str, Any]:
    document = get_point_balances_document(data_dir)
    if not is_point_balance_user_enabled(document, active_user_id):
        raise PointBalanceError("Point Balances are not enabled for this profile")
    users = list_users(data_dir)
    users_by_id = {user["id"]: user for user in users}
    balances = _balances(data_dir, document)
    items = [
        item
        for item in document["items"]
        if item["enabled"]
    ]

    if document["balance_mode"] == "combined":
        balance = balances["shared"]
        columns = [
            {
                "key": "shared",
                "label": "Shared balance",
                "user_id": active_user_id,
                "balance": balance,
                "display_balance": f"{balance:,.0f}",
                "items": [item for item in items if item["cost"] <= balance],
            }
        ]
    else:
        columns = []
        for user_id, balance in balances.items():
            columns.append(
                {
                    "key": user_id,
                    "label": users_by_id[user_id]["display_name"],
                    "user_id": user_id,
                    "balance": balance,
                    "display_balance": f"{balance:,.0f}",
                    "items": [item for item in items if item["cost"] <= balance],
                }
            )
    return {
        "document": document,
        "columns": columns,
        "users": users,
        "active_user_id": active_user_id,
    }


def _clean_item_rows(
    item_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not isinstance(item_rows, list):
        raise PointBalanceError("Point Balance items must be a list")
    cleaned: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for item in item_rows:
        if not isinstance(item, dict):
            raise PointBalanceError("Each Point Balance item must be an object")
        item_id = item.get("id", "")
        if not item_id:
            item_id = str(uuid4())
        try:
            parsed_id = UUID(item_id)
        except (TypeError, ValueError) as error:
            raise PointBalanceError("Each item needs a valid ID") from error
        if parsed_id.version != 4 or str(parsed_id) != item_id or item_id in seen_ids:
            raise PointBalanceError("Point Balance item IDs must be unique UUIDs")
        name = item.get("name")
        if not isinstance(name, str):
            raise PointBalanceError("Item names must be text")
        name = name.strip()
        if not name or len(name) > 120:
            raise PointBalanceError("Item names must be 1 to 120 characters")
        name_key = name.casefold()
        if name_key in seen_names:
            raise PointBalanceError(f"An item named {name!r} already exists")
        try:
            cost = float(item.get("cost"))
        except (TypeError, ValueError) as error:
            raise PointBalanceError(f"Enter a valid point cost for {name!r}") from error
        if not math.isfinite(cost) or cost <= 0:
            raise PointBalanceError(f"Point cost for {name!r} must be greater than zero")
        if type(item.get("enabled")) is not bool:
            raise PointBalanceError(f"Item availability for {name!r} is invalid")
        cleaned.append(
            {
                "id": item_id,
                "name": name,
                "cost": cost,
                "enabled": item["enabled"],
            }
        )
        seen_ids.add(item_id)
        seen_names.add(name_key)
    return cleaned


def update_point_balance_settings(
    data_dir: str | Path,
    *,
    enabled: bool,
    hide_from_top_bar: bool,
    user_scope: str,
    user_ids: list[str],
    balance_mode: str,
    project_scope: str,
    project_ids: list[str],
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    if type(enabled) is not bool or type(hide_from_top_bar) is not bool:
        raise PointBalanceError("Point Balance enablement settings must be boolean")
    if user_scope not in {"all", "selected"}:
        raise PointBalanceError("Choose all users or selected users")
    if balance_mode not in {"combined", "per_user"}:
        raise PointBalanceError("Choose combined or per-user balances")
    if project_scope not in {"all", "selected"}:
        raise PointBalanceError("Choose all Projects or selected Projects")

    valid_user_ids = {user["id"] for user in list_users(data_dir)}
    cleaned_user_ids = list(dict.fromkeys(user_ids))
    if any(user_id not in valid_user_ids for user_id in cleaned_user_ids):
        raise PointBalanceError("One or more selected users do not exist")
    valid_project_ids = {
        project["id"] for project in list_point_balance_projects(data_dir)
    }
    cleaned_project_ids = list(dict.fromkeys(project_ids))
    if any(project_id not in valid_project_ids for project_id in cleaned_project_ids):
        raise PointBalanceError("One or more selected Projects do not exist")
    cleaned_items = _clean_item_rows(items)

    def update(document: dict[str, Any]) -> dict[str, Any]:
        document.update(
            {
                "enabled": enabled,
                "hide_from_top_bar": hide_from_top_bar,
                "user_scope": user_scope,
                "user_ids": cleaned_user_ids,
                "balance_mode": balance_mode,
                "project_scope": project_scope,
                "project_ids": cleaned_project_ids,
                "items": cleaned_items,
            }
        )
        return document

    return update_json(_document_path(data_dir), update)


def _clean_positive_amount(value: Any) -> float:
    if isinstance(value, bool):
        raise PointBalanceError("Enter a positive point amount")
    try:
        amount = float(value)
    except (TypeError, ValueError) as error:
        raise PointBalanceError("Enter a positive point amount") from error
    if not math.isfinite(amount) or amount <= 0:
        raise PointBalanceError("Enter a positive point amount")
    return amount


def _ensure_actor_enabled(document: dict[str, Any], actor_user_id: str) -> None:
    if not is_point_balance_user_enabled(document, actor_user_id):
        raise PointBalanceError("Point Balances are not enabled for this profile")


def _append_transaction(
    data_dir: str | Path,
    *,
    actor_user_id: str,
    account_user_id: str,
    transaction_type: str,
    amount: float,
    item_id: str = "",
    item_name: str = "",
) -> dict[str, Any]:
    snapshot = get_point_balances_document(data_dir)
    if not snapshot["enabled"]:
        raise PointBalanceError("Point Balances are disabled")
    _ensure_actor_enabled(snapshot, actor_user_id)
    earned = _earned_points_by_user(data_dir, snapshot)
    result: dict[str, Any] = {}

    def update(document: dict[str, Any]) -> dict[str, Any]:
        for key in (
            "enabled",
            "user_scope",
            "user_ids",
            "balance_mode",
            "project_scope",
            "project_ids",
        ):
            if document[key] != snapshot[key]:
                raise PointBalanceError(
                    "Point Balance settings changed; reload and try again"
                )
        if not document["enabled"]:
            raise PointBalanceError("Point Balances are disabled")
        _ensure_actor_enabled(document, actor_user_id)

        if document["balance_mode"] == "combined":
            account_id = actor_user_id
            current_balance = _balances_from_earned(document, earned)["shared"]
        else:
            valid_accounts = set(earned)
            if account_user_id not in valid_accounts:
                raise PointBalanceError("This profile is not enabled for Point Balances")
            account_id = account_user_id
            current_balance = _balances_from_earned(document, earned).get(
                account_id,
                0.0,
            )

        transaction_amount = amount
        item_name = None
        if transaction_type == "purchase":
            item = next(
                (
                    configured
                    for configured in document["items"]
                    if configured["id"] == item_id and configured["enabled"]
                ),
                None,
            )
            if item is None:
                raise PointBalanceError("That spending item is not available")
            transaction_amount = item["cost"]
            item_name = item["name"]
        elif transaction_type not in {"manual_add", "manual_subtract"}:
            raise PointBalanceError("Unknown Point Balance transaction")

        if (
            transaction_type in {"purchase", "manual_subtract"}
            and transaction_amount > current_balance
        ):
            raise PointBalanceError("There are not enough points for that transaction")

        transaction = {
            "id": str(uuid4()),
            "timestamp_et": eastern_timestamp(),
            "type": transaction_type,
            "user_id": account_id,
            "actor_user_id": actor_user_id,
            "amount": transaction_amount,
            "item_id": item_id or "",
            "item_name": item_name or "",
        }
        document["transactions"].append(transaction)
        result.update(transaction)
        return document

    update_json(_document_path(data_dir), update)
    return result


def purchase_point_balance_item(
    data_dir: str | Path,
    *,
    actor_user_id: str,
    account_user_id: str,
    item_id: str,
) -> dict[str, Any]:
    return _append_transaction(
        data_dir,
        actor_user_id=actor_user_id,
        account_user_id=account_user_id,
        transaction_type="purchase",
        amount=0,
        item_id=item_id,
    )


def adjust_point_balance(
    data_dir: str | Path,
    *,
    actor_user_id: str,
    account_user_id: str,
    operation: str,
    amount: Any,
) -> dict[str, Any]:
    if operation not in {"add", "subtract"}:
        raise PointBalanceError("Choose whether to add or subtract points")
    return _append_transaction(
        data_dir,
        actor_user_id=actor_user_id,
        account_user_id=account_user_id,
        transaction_type="manual_add" if operation == "add" else "manual_subtract",
        amount=_clean_positive_amount(amount),
    )
