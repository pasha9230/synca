"""The panel's side of «Выгрузить» (export_any): who the person is (the right on money, the office or a point / a client), the window's
values for a page, and the answer with the file. A section's route reads its own filters, builds its rows and calls send()."""
from __future__ import annotations

from typing import Callable, Iterable, List

from flask import abort, current_app, request

from .. import export_any, functions
import dataclasses
import hashlib

from flask import session

from .common import csrf_token, current_user, get_conn, has_right, local_today, now_iso, sees, sums_seen

NEVER = ("point", "client")              # a point and a client never see our purchase, profit, bonus, ЕЖ — nor the office's fields


def office() -> bool:
    return current_user()["role"] not in NEVER                         # «Работать как точка»: the role is «point» then


def money() -> bool:
    return office() and has_right("money")


# a column switched per role in «Роли и права» (functions.py): (the section of the Spec, the field) → the function
FIELD_FN = {("km_queue", "bonus"): "km_bonus", ("km_queue", "note"): "km_bonus",
            ("b2b_clients", "debt"): "money", ("b2b_clients", "limit"): "money", ("b2b_clients", "balance"): "money"}
FIELD_FN.update({("b2b_companies", key): "money" for key in ("debt", "limit", "left", "balance", "bonus")})
# the money columns of the pages that are not the analytics' (2026-12-14): each by its own «Видеть …» (common.sees), not the right «money»
FIELD_KIND = {("orders", "cost"): "purchase", ("orders", "bonus"): "bonus", ("orders", "profit"): "profit",
              ("catalog", "purchase"): "purchase", ("catalog", "markup"): "purchase",     # ₽ over the purchase beside the price: the purchase itself (2026-12-27)
              ("prices", "purchase"): "purchase",
              # «Аналитика» (analytics_export, 2026-12-16): the page is the money right's, the purchase / the profit / the bonus each by its own;
              # «Маржа» there is a share of the supplier's price: with the profit it gives the price
              ("anl_econ_brands", "profit"): "profit", ("anl_econ_brands", "margin_pct"): "purchase", ("anl_econ_brands", "sold_profit"): "profit",
              ("anl_econ_items", "supplier_price"): "purchase", ("anl_econ_items", "cost"): "purchase", ("anl_econ_items", "bonus"): "bonus",
              ("anl_econ_items", "margin"): "profit", ("anl_econ_items", "set4"): "profit", ("anl_econ_items", "margin_pct"): "purchase",
              ("anl_econ_items", "sold_profit"): "profit", ("anl_econ_funnel", "margin"): "profit",
              ("fin_sales", "price"): "purchase", ("fin_sales", "cost"): "purchase", ("fin_sales", "bonus"): "bonus",
              ("fin_sales", "monthly"): "bonus", ("fin_sales", "margin"): "profit",
              ("fin_report", "cost"): "purchase", ("fin_report", "margin"): "profit", ("fin_report", "net"): "profit",
              ("fin_report", "owner"): "profit", ("fin_report", "partner"): "profit",
              # «Дашборд» (dash_export): «Из наценки в чистую прибыль» is the profit whole, its file is refused (routes_finance_dash)
              ("dash_trend_day", "profit"): "profit", ("dash_trend_week", "profit"): "profit", ("dash_sizes", "profit_per_tyre"): "profit",
              ("dash_brands", "profit_per_tyre"): "profit",
              ("ads", "margin"): "profit", ("ads", "profit"): "profit", ("ads", "romi"): "profit", ("ads_brands", "profit"): "profit"}
# the files with the turnover beside: by the rule of their pages (common.sums_seen), a column left never gives back the hidden one
TOGETHER = ("anl_", "fin_", "dash_", "ads")
MONEY_STAYS = ("dash_", "ads")           # their columns were the right «money»'s already: the window goes on marking them «₽»


def allowed(spec: export_any.Spec) -> bool:
    """«Выгрузить» of this section is on for the person (functions «export_*», on by default)."""
    fn = functions.of_spec(spec.section)
    return fn is None or has_right(fn)


def _visible(spec: export_any.Spec) -> export_any.Spec:
    """The spec without the columns a function of the role hides."""
    hidden = {k for (section, k), fn in FIELD_FN.items() if section == spec.section and not has_right(fn)}
    kinds = {k: kind for (section, k), kind in FIELD_KIND.items() if section == spec.section}
    if not hidden and not kinds:
        return spec
    fields = []
    seen = sums_seen() if spec.section.startswith(TOGETHER) else {kind for kind in kinds.values() if sees(kind)}
    for f in spec.fields:
        if f.key in hidden:
            continue
        if f.key in kinds:
            if kinds[f.key] not in seen:
                continue
            if not spec.section.startswith(MONEY_STAYS):
                f = dataclasses.replace(f, who=export_any.OFFICE)      # seen by its own function (never a point nor a client: sees)
        fields.append(f)
    return dataclasses.replace(spec, fields=fields)


def mark() -> str:
    """The sign of the window in the address (`xk`): only a choice sent from one's own window is remembered — a link from elsewhere still
    gives the file but never changes «Как в прошлый раз». Derived from the session's token, never the token itself (it would sit in the
    history and in the logs)."""
    return hashlib.sha256(("export:" + csrf_token()).encode("utf-8")).hexdigest()[:16]


def window(spec: export_any.Spec, action: str, carry=None) -> dict:
    """The window «Выгрузить» of a page: the filters of the page (the address by default) go along with the choice. None: «Выгрузить» of
    the section is switched off for the person (the button is not drawn)."""
    if not allowed(spec):
        return None
    spec = _visible(spec)
    pairs = list(carry if carry is not None else request.args.items(multi=True))
    found = export_any.dialog(spec, money(), office(), action, [(k, v) for k, v in pairs if k != "xk"],
                              export_any.remembered(get_conn(), current_user()["login"], spec))
    return dict(found, mark=mark())


def chosen(spec: export_any.Spec, args=None) -> List[export_any.Field]:
    return export_any.pick(_visible(spec), request.args if args is None else args, money(), office())


def send(spec: export_any.Spec, rows: Callable[[List[export_any.Field]], Iterable[dict]], name: str = "", caption: str = "", dated: bool = True, total=None, args=None):
    """The file of the fields asked (or the defaults) from `rows(fields)`; the choice remembered when the window sent it (`x`)."""
    if not allowed(spec):
        abort(403)
    args = request.args if args is None else args                      # `args`: an address of before read as the window's (price_tools)
    fields = chosen(spec, args)
    fmt = export_any.fmt_of(args)
    data = export_any.write(spec, fields, rows(fields), fmt, caption, total)            # ImportError (no openpyxl): the caller tells it
    if args.get("x") == "1" and session.get("csrf") and args.get("xk") == mark():
        export_any.remember(get_conn(), current_user()["login"], spec, fields, fmt, now_iso())
    resp = current_app.response_class(data, mimetype=export_any.mimetype(fmt))
    stem = name or spec.filename or spec.section
    resp.headers["Content-Disposition"] = 'attachment; filename="%s.%s"' % ("%s-%s" % (stem, local_today().isoformat()) if dated else stem, fmt)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp
