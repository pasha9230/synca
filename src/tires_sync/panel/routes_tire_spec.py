"""«Вес и объём» (tire_spec, the owner 2026-12-04): the block of the catalog card (1 piece, a quantity typed → recounted at once by
tire_spec.js, `?qty=N` without a script) with the hand entry of the office, and the block of the order card (every position and in all).
Who enters: «Заказы» to change (the owner, the partner, the chats manager; never as a point: common.SECTION_OF, POINT_PAGES). A point sees
neither block."""
from __future__ import annotations

from urllib.parse import quote

from flask import abort, flash, redirect, request

from .. import tire_spec
from .common import author, can, can_post, current_user, get_conn, login_required, now_iso
from .routes_catalog_oth import _known

MAX_QTY = 9999


def _qty(raw) -> int:
    text = str(raw or "").strip()
    return min(int(text), MAX_QTY) if text.isascii() and text.isdigit() and int(text) > 0 else 4   # «²».isdigit() is True: int() would fail


def _office() -> bool:
    return current_user()["role"] not in ("point", "client")


def card_block(goods_id: str) -> dict:
    """The catalog card: the values of one tyre, the quantity asked (`?qty=`, 4 by default — a set), the lines and the log."""
    if not _office():
        return {}
    conn = get_conn()
    spec = tire_spec.get(conn, [goods_id]).get(str(goods_id))
    qty = _qty(request.args.get("qty"))
    return {"spec": spec or {}, "qty": qty, "one": tire_spec.line(spec, 1)["text"], "many": tire_spec.line(spec, qty)["text"],
            "log": tire_spec.log_of(conn, goods_id), "can_edit": can_post("tire_spec_save"),
            "weight_text": "" if not spec or spec["weight"] is None else ("%g" % spec["weight"]).replace(".", ","),
            "volume_text": "" if not spec or spec["volume"] is None else ("%g" % spec["volume"]).replace(".", ",")}


def order_block(items) -> dict:
    """The order card: None for a point (and for a person without «Заказы»), else tire_spec.order_rows."""
    if not _office() or not can("orders"):
        return None
    found = tire_spec.order_rows(get_conn(), items)
    return found if found["total"] else None


def register(app) -> None:
    app.jinja_env.globals["tire_spec_card"] = card_block
    app.jinja_env.globals["tire_spec_order"] = order_block

    @app.route("/catalog/item/<goods_id>/spec", methods=["POST"])
    @login_required
    def tire_spec_save(goods_id):
        """Save the weight and the volume of one tyre (an empty field clears it); the change goes to the log."""
        conn = get_conn()
        if not _known(conn, goods_id):
            abort(404)
        back = "/catalog/item/" + quote(goods_id, safe="")
        try:
            weight = tire_spec.parse(request.form.get("weight"), "Вес", tire_spec.MAX_KG)
            volume = tire_spec.parse(request.form.get("volume"), "Объём", tire_spec.MAX_M3)
            before, after = tire_spec.save(conn, goods_id, weight, volume, now_iso(), author())
            flash("Вес и объём 1 шт.: %s → %s." % (before, after) if before != after else "Вес и объём не изменились.")
        except tire_spec.SpecError as err:
            flash(str(err))
        return redirect(back + "#tire-spec")
