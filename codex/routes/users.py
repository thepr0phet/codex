"""User selection routes."""

from flask import Blueprint, abort, redirect, request

from codex.services.users import (
    UserError,
    UserNotFoundError,
    create_user,
    set_ip_user,
)


users_bp = Blueprint("users", __name__)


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
        abort(400, str(error))
    return redirect("/")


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
    return redirect(request.referrer or "/")
