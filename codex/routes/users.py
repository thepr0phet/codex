"""User selection routes."""

from flask import Blueprint, abort, redirect, request
from urllib.parse import urlencode

from codex.services.users import (
    UserError,
    UserNotFoundError,
    create_user,
    rename_user,
    set_ip_user,
)


users_bp = Blueprint("users", __name__)


def _return_path() -> str:
    path = request.form.get("return_to", "/")
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/"
    return path


def _redirect_with_member_error(message: str):
    path = _return_path()
    separator = "&" if "?" in path else "?"
    return redirect(f"{path}{separator}{urlencode({'member_error': message})}")


@users_bp.post("/users/create")
def add_user():
    data_dir = request.environ["DATA_DIR"]
    address = request.remote_addr
    if not address:
        abort(400, "Cannot determine this browser's IP address")
    try:
        user = create_user(data_dir, request.form.get("display_name", ""))
        set_ip_user(data_dir, address, user["id"])
    except UserError as error:
        return _redirect_with_member_error(str(error))
    return redirect(_return_path())


@users_bp.post("/users/select")
def select_user():
    data_dir = request.environ["DATA_DIR"]
    user_id = request.form.get("user_id", "")
    address = request.remote_addr
    if not address:
        abort(400, "Cannot determine this browser's IP address")
    try:
        set_ip_user(data_dir, address, user_id)
    except UserNotFoundError as error:
        abort(404, str(error))
    return_path = (
        _return_path()
        if "return_to" in request.form
        else request.referrer or "/"
    )
    return redirect(return_path)


@users_bp.post("/users/<user_id>/rename")
def rename_user_route(user_id: str):
    data_dir = request.environ["DATA_DIR"]
    try:
        rename_user(data_dir, user_id, request.form.get("display_name", ""))
    except UserNotFoundError as error:
        abort(404, str(error))
    except UserError as error:
        return _redirect_with_member_error(str(error))
    return redirect(_return_path())
