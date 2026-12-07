"""Point Balance page and transaction routes."""

from flask import Blueprint, abort, redirect, render_template, request

from codex.services.point_balances import (
    PointBalanceError,
    adjust_point_balance,
    get_point_balances_document,
    is_point_balance_user_enabled,
    point_balance_overview,
    purchase_point_balance_item,
)
from codex.services.workspace import get_active_user_id


point_balances_bp = Blueprint("point_balances", __name__)


def _data_dir() -> str:
    return request.environ["DATA_DIR"]


def _active_user_id() -> str | None:
    return get_active_user_id(_data_dir(), request.remote_addr)


def _render_point_balances(error: str | None = None, status: int = 200):
    user_id = _active_user_id()
    document = get_point_balances_document(_data_dir())
    if user_id is None or not is_point_balance_user_enabled(document, user_id):
        abort(404)
    overview = point_balance_overview(_data_dir(), user_id)
    success = None
    if request.args.get("purchase") == "complete":
        success = "Purchase completed."
    elif request.args.get("adjustment") == "saved":
        success = "Point Balance adjustment saved."
    return (
        render_template(
            "point_balances.html",
            **overview,
            error=error,
            success=success,
        ),
        status,
    )


@point_balances_bp.get("/point-balances")
def point_balances_page():
    document = get_point_balances_document(_data_dir())
    user_id = _active_user_id()
    if user_id is None or not is_point_balance_user_enabled(document, user_id):
        abort(404)
    return _render_point_balances()


@point_balances_bp.post("/point-balances/purchase")
def buy_point_balance_item():
    actor_user_id = _active_user_id()
    if actor_user_id is None:
        abort(404)
    try:
        purchase_point_balance_item(
            _data_dir(),
            actor_user_id=actor_user_id,
            account_user_id=request.form.get("account_user_id", ""),
            item_id=request.form.get("item_id", ""),
        )
    except PointBalanceError as error:
        return _render_point_balances(str(error), 400)
    return redirect("/point-balances?purchase=complete")


@point_balances_bp.post("/point-balances/adjust")
def adjust_point_balance_route():
    actor_user_id = _active_user_id()
    if actor_user_id is None:
        abort(404)
    try:
        adjust_point_balance(
            _data_dir(),
            actor_user_id=actor_user_id,
            account_user_id=request.form.get("account_user_id", ""),
            operation=request.form.get("operation", ""),
            amount=request.form.get("amount", ""),
        )
    except PointBalanceError as error:
        return _render_point_balances(str(error), 400)
    return redirect("/point-balances?adjustment=saved")
