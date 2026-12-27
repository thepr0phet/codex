"""CODEX Flask application package."""

import gzip
from pathlib import Path

from flask import Flask, g, redirect, render_template, request

from codex.access import bind_host_for_settings, deny_unapproved_request, load_access_settings
from codex.bootstrap import bootstrap_data
from codex.config import get_data_dir
from codex.routes.settings import settings_bp
from codex.routes.lists import lists_bp
from codex.routes.dashboards import dashboards_bp
from codex.routes.users import users_bp
from codex.routes.points import points_bp
from codex.routes.point_balances import point_balances_bp
from codex.routes.projects import projects_bp
from codex.services.todo_lists import list_lists
from codex.services.workspace import (
    get_active_user_id,
    get_blinders_settings,
    get_profile_settings,
    get_profile_theme,
    THEME_FONT_STACKS,
    THEME_PRESET_FONTS,
    THEME_PRESETS,
)
from codex.services.dashboards import list_dashboards
from codex.services.point_balances import (
    get_point_balances_document,
    is_point_balance_user_enabled,
)
from codex.services.users import list_users
from codex.storage import begin_request_cache, end_request_cache
from codex.storage.backup import MAX_ARCHIVE_BYTES


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_mapping(
        DATA_DIR=get_data_dir(),
        MAX_CONTENT_LENGTH=MAX_ARCHIVE_BYTES + 1024 * 1024,
    )
    if test_config is not None:
        app.config.update(test_config)
    static_dir = Path(app.static_folder or "")
    app.config["STATIC_ASSET_VERSION"] = str(
        max(
            (static_dir / "css/app.css").stat().st_mtime_ns,
            (static_dir / "css/themes.css").stat().st_mtime_ns,
            (static_dir / "js/custom-select.js").stat().st_mtime_ns,
            (static_dir / "js/profile-menu.js").stat().st_mtime_ns,
            (static_dir / "js/in-place-settings.js").stat().st_mtime_ns,
            (static_dir / "js/confirmation-dialog.js").stat().st_mtime_ns,
        )
    )
    app.config["SETUP_REQUIRED"] = bootstrap_data(Path(app.config["DATA_DIR"]))
    access_settings = load_access_settings(app.config["DATA_DIR"])
    app.config["ACCESS_MODE"] = access_settings["access_mode"]
    app.config["ALLOWED_IPS"] = access_settings["allowed_ips"]
    app.config["BIND_HOST"] = bind_host_for_settings(access_settings)
    app.config["SERVICE_PORT"] = access_settings.get("service_port", 5000)
    app.register_blueprint(settings_bp)
    app.register_blueprint(lists_bp)
    app.register_blueprint(dashboards_bp)
    app.register_blueprint(users_bp)
    app.register_blueprint(points_bp)
    app.register_blueprint(point_balances_bp)
    app.register_blueprint(projects_bp)

    @app.before_request
    def begin_storage_request_cache():
        g.storage_request_cache_token = begin_request_cache()

    @app.teardown_request
    def end_storage_request_cache(error: BaseException | None = None):
        token = getattr(g, "storage_request_cache_token", None)
        if token is not None:
            end_request_cache(token)

    @app.context_processor
    def workspace_navigation():
        data_dir = app.config["DATA_DIR"]
        user_id = get_active_user_id(data_dir, request.remote_addr)
        users = list_users(data_dir)
        visibility = get_profile_settings(data_dir, user_id)
        visible_lists = []
        if user_id:
            visible_lists = [
                todo_list
                for todo_list in list_lists(data_dir, user_id)
                if todo_list["id"] not in visibility["hidden_lists"]
            ]
        visible_dashboards = []
        if user_id:
            visible_dashboards = [
                dashboard
                for dashboard in list_dashboards(data_dir, user_id)
                if dashboard["id"] not in visibility["hidden_dashboards"]
            ]
        nav_items = [
            {
                "key": f"dashboard:{dashboard['id']}",
                "kind": "dashboard",
                "id": dashboard["id"],
                "name": dashboard["name"],
                "url": f"/dashboards/{dashboard['id']}",
            }
            for dashboard in visible_dashboards
        ]
        if not visibility["hidden_all_tasks"]:
            nav_items.append({
                "key": "list:all",
                "kind": "list",
                "id": "all",
                "name": "All Tasks",
                "url": "/lists/all",
            })
        nav_items.extend(
            {
                "key": f"list:{todo_list['id']}",
                "kind": "list",
                "id": todo_list["id"],
                "name": todo_list["name"],
                "url": f"/lists/{todo_list['id']}",
            }
            for todo_list in visible_lists
        )
        stored_order = visibility.get("top_nav_order", [])
        order_rank = {
            item_id: index for index, item_id in enumerate(stored_order)
            if isinstance(item_id, str)
        }
        default_order_rank = {
            item["key"]: index for index, item in enumerate(nav_items)
        }
        nav_items.sort(
            key=lambda item: (
                order_rank.get(
                    item["key"],
                    len(order_rank) + default_order_rank[item["key"]],
                )
            )
        )
        visible_dashboards.sort(
            key=lambda item: order_rank.get(
                f"dashboard:{item['id']}",
                len(order_rank),
            )
        )
        visible_lists.sort(
            key=lambda item: order_rank.get(f"list:{item['id']}", len(order_rank))
        )
        point_balances = get_point_balances_document(data_dir)
        theme = get_profile_theme(data_dir, user_id)
        color_scheme = "dark" if theme["preset"] == "midnight" else "light"
        palette = (
            THEME_PRESETS[theme["preset"]]
            if theme["preset"] in THEME_PRESETS
            else theme["custom"]
        )
        button_radius = {
            "rounded": "8px",
            "square": "0px",
            "pill": "999px",
        }[theme["button_style"]]
        border_width = {
            "thin": "1px",
            "medium": "2px",
            "strong": "3px",
        }[theme["border_strength"]]
        border_style = (
            "solid" if theme["border_style"] == "none" else theme["border_style"]
        )
        box_border_color = (
            "transparent"
            if theme["border_style"] == "none"
            else theme["border_color"]
        )
        card_border = f"{border_width} {border_style} {box_border_color}"
        theme_css = ""
        if theme["preset"] != "legacy":
            font_name = THEME_PRESET_FONTS.get(theme["preset"], theme["font"])
            is_midnight = theme["preset"] == "midnight"
            primary_button_text = "#0b1220" if is_midnight else palette["nav_text"]
            secondary_button_background = (
                "#374151" if is_midnight else palette["surface"]
            )
            secondary_button_text = palette["text"]
            secondary_button_border = "#6b7280" if is_midnight else palette["border"]
            action_button_background = (
                "#374151" if is_midnight else palette["surface"]
            )
            theme_css = (
                f"@import url('/static/css/themes.css?v={app.config['STATIC_ASSET_VERSION']}');"
                ":root{"
                f"color-scheme:{color_scheme};"
                f"--codex-font:{THEME_FONT_STACKS[font_name]};"
                f"--codex-bg:{palette['background']};"
                f"--codex-surface:{palette['surface']};"
                f"--codex-text:{palette['text']};"
                f"--codex-muted:{palette['muted']};"
                f"--codex-primary:{palette['primary']};"
                f"--codex-primary-button-text:{primary_button_text};"
                f"--codex-secondary-button-bg:{secondary_button_background};"
                f"--codex-secondary-button-text:{secondary_button_text};"
                f"--codex-secondary-button-border:{secondary_button_border};"
                f"--codex-action-button-bg:{action_button_background};"
                f"--codex-action-button-text:{palette['text']};"
                f"--codex-action-button-border:{secondary_button_border};"
                "--codex-danger-button-bg:#b91c1c;"
                "--codex-danger-button-text:#ffffff;"
                f"--codex-accent:{palette['accent']};"
                f"--codex-nav:{palette['nav']};"
                f"--codex-nav-text:{palette['nav_text']};"
                f"--codex-border-color:{palette['border']};"
                f"--codex-box-border-color:{box_border_color};"
                f"--codex-border-width:{border_width};"
                f"--codex-border-style:{border_style};"
                f"--codex-card-border:{card_border};"
                f"--codex-button-radius:{button_radius};"
                "}"
            )
        point_balances_enabled = is_point_balance_user_enabled(
            point_balances,
            user_id,
        )
        return {
            "theme_css": theme_css,
            "visible_lists": visible_lists,
            "visible_dashboards": visible_dashboards,
            "visible_nav_items": nav_items,
            "navigation_divider_enabled": visibility["top_nav_divider_enabled"],
            "hidden_all_tasks": visibility["hidden_all_tasks"],
            "blinders_enabled": get_blinders_settings(data_dir)["enabled"],
            "point_balances_nav_visible": (
                point_balances_enabled
                and visibility["show_point_balances_in_top_bar"]
                and not point_balances["hide_from_top_bar"]
            ),
            "point_balances_menu_visible": point_balances_enabled,
            "show_assets_in_top_bar": visibility["show_assets_in_top_bar"],
            "show_log_points_in_top_bar": visibility[
                "show_log_points_in_top_bar"
            ],
            "show_time_based_tasks_in_top_bar": visibility[
                "show_time_based_tasks_in_top_bar"
            ],
            "show_settings_in_top_bar": visibility["show_settings_in_top_bar"],
            "active_user_id": user_id,
            "users": users,
        }

    @app.before_request
    def enforce_access():
        request.environ["DATA_DIR"] = app.config["DATA_DIR"]
        settings = {
            "access_mode": app.config["ACCESS_MODE"],
            "allowed_ips": app.config["ALLOWED_IPS"],
        }
        denial = deny_unapproved_request(settings)
        if denial is not None:
            return denial
        return None

    @app.after_request
    def compress_html(response):
        if (
            response.status_code != 200
            or response.mimetype != "text/html"
            or response.direct_passthrough
        ):
            return response

        vary = response.headers.get("Vary", "")
        vary_values = {value.strip().casefold() for value in vary.split(",")}
        if "accept-encoding" not in vary_values:
            response.headers["Vary"] = ", ".join(filter(None, (vary, "Accept-Encoding")))

        if (
            response.headers.get("Content-Encoding")
            or request.accept_encodings.quality("gzip") <= 0
        ):
            return response

        body = response.get_data()
        if len(body) < 512:
            return response

        compressed = gzip.compress(body, compresslevel=5, mtime=0)
        if len(compressed) >= len(body):
            return response

        response.set_data(compressed)
        response.headers["Content-Encoding"] = "gzip"
        return response

    @app.get("/")
    def index():
        return redirect("/assets")

    return app
