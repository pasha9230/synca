"""The base of the new design (the owner 2026-11-02, base-plan): «Новый вид» — per role group (клиент, точка, офис) off / at the owner's
only / at everybody's, kept in app_state ui_new.<group>; body.ui-new switches the style «Строгий» on. And «Работать как …» for the
owner and the partner: the menu's list of the points, the B2B clients and the driver, the session's mode, «Выйти» (the rules of the mode
are in common.current_user)."""
from __future__ import annotations

from flask import abort, current_app, flash, g, make_response, redirect, render_template, request, session

from .. import order_points as points, roles, store
from .common import AS_POINT_ROLES, acting_level, acting_people, acting_person, acting_point, author, current_user, end_as_point, get_conn, now_iso

UI_GROUPS = {"client": "Клиент", "point": "Точка", "office": "Офис: партнёр, менеджер чатов, наблюдатель"}
UI_STATES = {"off": "Выкл", "owner_only": "Только у администратора", "all": "У всех"}
UI_KEY = "ui_new.%s"
VIEWERS = frozenset({"owner", "partner"})            # «только у владельца»: the owner and the partner see it
# A stage's colour is kept as the code of the old palette (order_stage.color, «Настройка воронки»: orders.DEFAULT_STAGES, from_point, the
# column's default). Under body.ui-new it is drawn from the tokens of «Строгий» (panel.css, --stage-*; lane design-colors); a code
# of the owner's own: the neutral --stage-other. The base and the setting are never changed; the old view keeps the stored code.
STAGE_TOKENS = {"#7F56D9": "violet", "#9E77ED": "violet-light", "#2E90FA": "blue", "#0BA5EC": "sky", "#F79009": "amber",
                "#EF6820": "orange", "#17B26A": "green", "#0E9384": "teal", "#667085": "gray", "#DC6803": "amber-dark",
                "#079455": "green-dark", "#D92D20": "red", "#B54708": "brown", "#98A2B3": "gray-light"}


def ui_group(role: str) -> str:
    return role if role in ("client", "point") else "office"


def ui_state(conn, group: str) -> str:
    value = store.get_state(conn, UI_KEY % group)
    return value if value in UI_STATES else "off"


def ui_new() -> bool:
    """body.ui-new for this page: the state of the role looked at is «у всех», or «только у владельца» and the person is the owner or
    the partner. The role looked at: the person's own (as a point: the point's), the client's in «Каталог глазами клиента»."""
    user = current_user()
    if not user["login"]:
        return False
    group = "client" if request.endpoint == "users_client_preview" else ui_group(user["role"])
    state = ui_state(get_conn(), group)
    return state == "all" or (state == "owner_only" and user["real_role"] in VIEWERS)


def point_new() -> bool:
    """The point's screens of the new design (lane port-point, the prototype's role «Точка»): a point's manager with «Точка» on for them, or
    the owner and the partner working as a point with «только у владельца» / «у всех». Off: the pages exactly as before."""
    return current_user()["role"] == "point" and ui_new()


def point_page(template: str) -> str:
    """The template of a point's page: point2/<template> while point_new(), the old one otherwise (the same values, the same forms)."""
    return "point2/" + template if point_new() else template


def office_new() -> bool:
    """The office's screens of the new design (lane port-office-orders, the prototype's role «Офис»: «Заказы», «Список», the card variant C):
    anybody but a point and a client with «Офис» on for them («только у владельца»: the owner and the partner). Off: the pages as before."""
    return ui_group(current_user()["role"]) == "office" and ui_new()


def office_page(template: str) -> str:
    """The template of an office page: office2/<template> while office_new(), the old one otherwise (the same values, the same forms)."""
    return "office2/" + template if office_new() else template


def stage_color(color, new: bool) -> str:
    """The colour to draw a stage with: the stored code in the old view, var(--stage-…) of «Строгий» in the new one (STAGE_TOKENS)."""
    if not new:
        return color
    return "var(--stage-%s)" % STAGE_TOKENS.get(str(color or "").strip().upper(), "other")


CLIENTS_SHOWN = 200             # the clients in the list at most: the rest by the search
CLIENTS_SEARCH = 8              # more clients than this: the field of the search


def work_as_choices(q: str = "") -> dict:
    """«Работать как …» of the menu and of its page: {"points", "clients", "clients_n", "more", "search", "drivers", "driver", "b2b"} — the
    owner and the partner only, what each may work as (common.acting_level); {} for anybody else."""
    user = current_user()
    if user["real_role"] not in AS_POINT_ROLES:
        return {}
    conn = get_conn()
    own = roles.perms_of(conn, user["real_login"], current_app.config["AUTHOR"])
    from .. import b2b_groups, b2b_methods
    partners = b2b_methods.point_ids(conn)               # the point of a «Пункт B2B-партнёра» is the client's, under «Как B2B…» (2026-12-26)
    out = {"points": [p for p in points.list_points(conn) if p["id"] not in partners], "b2b": bool(acting_level(own, "client")),
           "driver": bool(acting_level(own, "driver")),
           "clients": [], "clients_n": 0, "more": 0, "search": False, "drivers": [], "q": q}
    if out["b2b"]:
        found = acting_people(conn, "client")
        names = {c["id"]: c["name"] for c in b2b_groups.companies(conn)}
        of = b2b_groups.companies_of(conn)
        for c in found:                                  # a point of a company: «Компания › точка», the company's points side by side
            cid = of.get(c["login"])
            c["company"] = names.get(cid, "") if cid else ""
        found = sorted(found, key=lambda c: ((c["company"] or c["name"]).casefold(), c["company"] == "", c["name"].casefold()))
        for c in found:
            if c["company"]:
                c["name"] = "%s › %s" % (c["company"], c["name"])
        out["search"] = len(found) > CLIENTS_SEARCH
        needle = " ".join(str(q or "").split()).casefold()[:60]
        if needle:
            found = [c for c in found if needle in (c["name"] + " " + c["login"]).casefold()]
        out.update(clients=found[:CLIENTS_SHOWN], clients_n=len(found), more=max(0, len(found) - CLIENTS_SHOWN))
    if out["driver"]:
        out["drivers"] = acting_people(conn, "driver")
    return out


def work_as_menu() -> dict:
    """The list of the office's menu: not while working as somebody (the bar's «Сменить» opens the page then)."""
    return {} if current_user().get("acting") else work_as_choices()


def register(app) -> None:
    app.jinja_env.globals.update(ui_new=ui_new, point_new=point_new, office_new=office_new, work_as_menu=work_as_menu)

    def stage_color_filter(color):                       # {{ stage.color|stage_color }}: ui_new() once per request (a list: a row each)
        if "ui_new_page" not in g:
            g.ui_new_page = ui_new()
        return stage_color(color, g.ui_new_page)
    app.jinja_env.filters["stage_color"] = stage_color_filter

    @app.route("/ui-new", methods=["GET", "POST"])
    def ui_new_page():
        conn = get_conn()
        if request.method == "POST":
            wanted = {group: request.form.get(group, "") for group in UI_GROUPS}
            if any(state not in UI_STATES for state in wanted.values()):     # all checked before any is written
                abort(400)
            changed = []
            for group, new in wanted.items():
                old = ui_state(conn, group)
                if new != old:
                    store.set_state(conn, UI_KEY % group, new)
                    store.write_audit(conn, now_iso(), author(), "ui_new", {"group": group, "from": old, "to": new})
                    changed.append(group)
            flash("Сохранено." if changed else "Изменений нет.", "ok" if changed else "info")
            return redirect("/ui-new")
        return render_template("ui_new.html", groups=UI_GROUPS, states=UI_STATES, current={g: ui_state(conn, g) for g in UI_GROUPS})

    def _start(key: str, value, detail: dict) -> None:
        """The session takes the mode; another one held ends first (the owner 2026-12-20: «переключение сразу»)."""
        switched = bool(current_user().get("acting"))
        end_as_point(session["user"], "switch")
        session[key] = value
        g.pop("user_info", None)
        if switched or key != "as_point":
            session.pop("csrf", None)                                   # a page left open in another tab never acts as the next one
        store.write_audit(get_conn(), now_iso(), session["user"], "as_point_start" if key == "as_point" else "as_client_start" if key == "as_client" else "as_driver_start", detail)

    def _own_perms() -> dict:
        return roles.perms_of(get_conn(), session["user"], current_app.config["AUTHOR"])

    @app.route("/as-point", methods=["POST"])
    def as_point_start():
        user = current_user()
        if user["real_role"] not in AS_POINT_ROLES:                     # check_access refused it already; twice for a right
            abort(403)
        point = acting_point(get_conn(), user["real_role"], request.form.get("point_id", ""))
        if point is None:
            abort(400)
        _start("as_point", point["id"], {"point": point["id"], "name": point["name"]})
        return redirect("/my-point")

    def _start_person(role: str):
        user = current_user()
        if user["real_role"] not in AS_POINT_ROLES:
            abort(403)
        person = acting_person(get_conn(), user["real_role"], _own_perms(), role, request.form.get("login", ""))
        if person is None:                                              # no such one, switched off, deleted, not a client / a driver
            abort(400)
        _start("as_" + role, person["login"], {"login": person["login"], "name": person["name"]})

    @app.route("/as-client", methods=["POST"])
    def as_client_start():
        _start_person("client")
        return redirect("/shop")

    @app.route("/as-driver", methods=["POST"])
    def as_driver_start():
        _start_person("driver")
        return redirect("/driver")

    @app.route("/as-point/stop", methods=["POST"])
    def as_point_stop():
        if current_user()["real_role"] not in AS_POINT_ROLES:
            abort(403)
        end_as_point(session["user"], "exit")
        return redirect("/")

    @app.route("/work-as")
    def work_as_page():
        """The same list as a page: «Сменить» of the bar (the client's and the driver's pages run no script of ours), the search of many clients."""
        response = make_response(render_template("work_as.html", wa=work_as_choices(request.args.get("q", "")[:60])))
        response.headers["Cache-Control"] = "private, no-store"
        return response
