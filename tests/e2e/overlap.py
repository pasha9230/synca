"""The layout audit: elements that run into each other. Every role signs in on the temporary base of tests/e2e/serve.py (invented data,
no network), opens every page of its menu and the tabs on them at the widths of E2E_WIDTHS (default 1440,1280,1024,768,375), then once
more with the inline sections (<details> whose content is not a popup: «Все фильтры», «Дополнительно»…) opened, and looks for:

  overlap   two visible buttons / links / fields / switches whose boxes cross by more than 2 px both ways (one inside the other is fine)
  outside   a control that sticks out of its card / form / panel or out of the screen (not inside a box that scrolls sideways)
  cut       the text of a button or a tab cut by its own box (no «…» on purpose)
  hscroll   the page itself scrolls sideways

    python tests/e2e/overlap.py [out]                    # default out: tests/e2e/shots/overlap (not in git); writes report.json and report.md
    E2E_ROLES=owner E2E_WIDTHS=1024 python tests/e2e/overlap.py out      # one role, one width (shards run in parallel: ~4 min a width)
    E2E_SHOTS=1 ...                                      # a screenshot of every screen with a finding (out/img/…)
    E2E_ONLY=/catalog ...                                # only the pages whose address starts with this

Only GET and the click on a <summary>: no form is sent but the login one. Nothing of the working base is touched (a fresh temporary
directory every run). The same finding on the same element at several widths/pages is one line of report.md."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE)]

import crawl  # noqa: E402
import serve  # noqa: E402

WIDTHS = {"1440": 900, "1280": 800, "1024": 768, "768": 1024, "375": 812}
ROLES = ("owner", "point1", "client1")
SHOTS = os.environ.get("E2E_SHOTS", "0") == "1"
ONLY = os.environ.get("E2E_ONLY", "")

# opens the closed <details> of the page whose content lies in the flow (a popup menu is position:absolute/fixed: left closed)
OPEN_INLINE = r"""
() => { let n = 0;
  for (const d of document.querySelectorAll('details:not([open])')) {
    if (d.closest('.menu-list, .tour, [data-tour-root]')) continue;
    d.open = true;
    const body = [...d.children].find(c => c.tagName !== 'SUMMARY');
    const pos = body ? getComputedStyle(body).position : 'static';
    if (!body || pos === 'absolute' || pos === 'fixed' || d.classList.contains('menu') || d.classList.contains('dropdown')) d.open = false; else n++;
  }
  return n; }
"""

PROBE = r"""
() => {
  const W = document.documentElement.clientWidth, out = {overlap: [], outside: [], cut: [], hscroll: 0};
  const name = el => { let s = el.tagName.toLowerCase(); if (el.id) s += '#' + el.id;
    const c = [...el.classList].filter(c => !/^is-|^has-/.test(c)).slice(0, 2); if (c.length) s += '.' + c.join('.'); return s; };
  const path = el => { const p = []; for (let e = el; e && e !== document.body && p.length < 3; e = e.parentElement) p.unshift(name(e)); return p.join(' > '); };
  const text = el => (el.innerText || el.value || el.placeholder || el.getAttribute('aria-label') || el.title || '').trim().replace(/\s+/g, ' ').slice(0, 40);
  const shown = el => { for (let e = el; e && e !== document.documentElement; e = e.parentElement) { const s = getComputedStyle(e);
      if (s.display === 'none' || s.visibility === 'hidden' || +s.opacity === 0) return false; } return true; };
  const box = el => { const r = el.getBoundingClientRect(); return r.width > 1 && r.height > 1 ? r : null; };
  const floating = el => { for (let e = el; e && e !== document.body; e = e.parentElement) { const p = getComputedStyle(e).position;
      if (p === 'fixed' || p === 'sticky' || (p === 'absolute' && e !== el)) return e; } return null; };
  const shut = el => { for (let d = el.closest('details:not([open])'); d; d = d.parentElement && d.parentElement.closest('details:not([open])')) {
      const s = d.querySelector(':scope > summary'); if (!(s && s.contains(el))) return true; } return false; };   // inside a closed <details>
  const noise = el => shut(el) || !!el.closest('.sr-only, .p2-sr, .visually-hidden, .tour, [data-tour-root], .modal-backdrop:not(.is-open), dialog:not([open]), [hidden], [aria-hidden=true]');
  // the part of a box a scroller lets be seen: a control under a scrolled-away edge is not on the screen
  const clip = (el, r) => { let L = r.left, T = r.top, R = r.right, B = r.bottom;
    for (let e = el.parentElement; e && e !== document.body; e = e.parentElement) { const s = getComputedStyle(e);
      if (s.overflowX !== 'visible' || s.overflowY !== 'visible') { const q = e.getBoundingClientRect();
        if (s.overflowX !== 'visible') { L = Math.max(L, q.left); R = Math.min(R, q.right); }
        if (s.overflowY !== 'visible') { T = Math.max(T, q.top); B = Math.min(B, q.bottom); } } }
    return R - L > 1 && B - T > 1 ? {left: L, top: T, right: R, bottom: B} : null; };
  const SEL = 'a[href], button, .btn, input:not([type=hidden]), select, textarea, summary, [role=button], [role=tab], [role=switch], label.toggle, .seg label';
  const ctl = [...document.querySelectorAll(SEL)].filter(e => !noise(e) && shown(e)).map(e => { const r = box(e); return r && [e, clip(e, r), r]; })
              .filter(x => x && x[1]);
  // hidden native inputs of styled options (opacity 0 / 1 px) were dropped by shown()/box(); an input inside its own label is one control
  for (let i = 0; i < ctl.length; i++) for (let j = i + 1; j < ctl.length; j++) {
    const [a, ra] = ctl[i], [b, rb] = ctl[j];
    if (a.contains(b) || b.contains(a)) continue;
    if ((a.tagName === 'LABEL' && a.control === b) || (b.tagName === 'LABEL' && b.control === a)) continue;
    const fa = floating(a), fb = floating(b); if (fa !== fb) continue;       // a sticky bar / popup over the page is by design
    const x = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left), y = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
    if (!(x > 2 && y > 2)) continue;
    // a link that wraps onto the next line has a box over both lines: compare its line pieces, not that box
    // a link in a line of text (inline, or inline-block with a 44 px finger zone on a phone): its words, not its padding
    const parts = e => { const s = getComputedStyle(e);
      if (s.display === 'inline' || (e.tagName === 'A' && s.display.startsWith('inline') && s.backgroundColor === 'rgba(0, 0, 0, 0)' && !parseFloat(s.borderTopWidth))) {
        const rg = document.createRange(); rg.selectNodeContents(e); const r = [...rg.getClientRects()].filter(q => q.width > 0 && q.height > 0);
        if (r.length) return r; }
      return [e.getBoundingClientRect()]; };
    let hit = null;
    for (const p of parts(a)) for (const q of parts(b)) { const px = Math.min(p.right, q.right) - Math.max(p.left, q.left), py = Math.min(p.bottom, q.bottom) - Math.max(p.top, q.top);
      if (px > 2 && py > 2) hit = [Math.round(px), Math.round(py)]; }
    if (hit) out.overlap.push({a: path(a), b: path(b), ta: text(a), tb: text(b), px: hit});
  }
  // a control sticking out of its card/form/section, or out of the screen
  const holder = el => el.parentElement && el.parentElement.closest('.card, form, fieldset, section, .panel, .modal, .o2-card, td, th, li, .field, .seg, .tabs');
  for (const [e, r, raw] of ctl) {
    if (floating(e)) continue;
    if (raw.right > W + 1 || raw.left < -1) { let scroll = false;
      for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) { const o = getComputedStyle(p).overflowX; if (o === 'auto' || o === 'scroll') { scroll = true; break; } }
      if (!scroll) out.outside.push({el: path(e), t: text(e), where: 'экран', px: Math.round(Math.max(raw.right - W, -raw.left))}); continue; }
    const h = holder(e); if (!h) continue; const hr = h.getBoundingClientRect(), hs = getComputedStyle(h);
    if (hs.overflowX !== 'visible') continue;
    const d = Math.max(raw.right - hr.right, hr.left - raw.left);
    if (d > 2 && h.tagName !== 'TD' && h.tagName !== 'TH') out.outside.push({el: path(e), t: text(e), where: name(h), px: Math.round(d)});
  }
  // a cut button / tab text
  for (const [e] of ctl) { if (!e.matches('button, .btn, [role=tab], .tabs a, .seg label, summary.btn')) continue; const s = getComputedStyle(e);
    if (s.textOverflow === 'ellipsis') continue;
    if ((s.overflowX !== 'visible' || s.whiteSpace === 'nowrap') && e.scrollWidth > e.clientWidth + 2 && e.clientWidth > 0 && text(e))
      out.cut.push({el: path(e), t: text(e), px: e.scrollWidth - e.clientWidth}); }
  const main = document.querySelector('.main');
  const sw = Math.max(document.documentElement.scrollWidth, document.body.scrollWidth);
  if (sw > W + 1) out.hscroll = sw - W;
  for (const k of ['overlap', 'outside', 'cut']) out[k] = out[k].slice(0, 25);
  return out;
}
"""


class Audit(crawl.Crawl):
    def __init__(self, base, out, seeded, chromium=""):
        super().__init__(base, out, seeded, chromium)
        self.findings = []

    def check(self, page, role, vp, path, state):
        try:
            probe = page.evaluate(PROBE)
        except Exception as err:
            self.findings.append(dict(role=role, vp=vp, page=path, state=state, kind="error", detail=str(err)[:160]))
            return 0
        n = 0
        for kind in ("overlap", "outside", "cut"):
            for item in probe[kind]:
                self.findings.append(dict(role=role, vp=vp, page=path, state=state, kind=kind, **item))
                n += 1
        if probe["hscroll"]:
            self.findings.append(dict(role=role, vp=vp, page=path, state=state, kind="hscroll", px=probe["hscroll"]))
            n += 1
        if n and SHOTS:
            name = "%s__%s__%s__%s.jpg" % (role, vp, crawl.slug(path), state)
            page.screenshot(path=str(self.out / "img" / name), full_page=True, type="jpeg", quality=50)
        return n

    def page(self, page, role, vp, path):
        try:
            page.goto(self.base + path, wait_until="networkidle", timeout=20000)
        except Exception:
            try:                                    # a page that keeps asking the server (polling) under a parallel run: the load event is enough
                page.goto(self.base + path, wait_until="load", timeout=30000)
            except Exception as err:
                self.findings.append(dict(role=role, vp=vp, page=path, state="load", kind="error", detail=str(err)[:160]))
                return
        page.add_style_tag(content=crawl.NO_TOUR)
        self.check(page, role, vp, path, "closed")
        if page.evaluate(OPEN_INLINE):
            page.wait_for_timeout(100)
            self.check(page, role, vp, path, "open")

    def role(self, login, orders_of):
        for vp, height in WIDTHS.items():
            if os.environ.get("E2E_WIDTHS") and vp not in os.environ["E2E_WIDTHS"].split(","):
                continue
            phone = dict(is_mobile=True, has_touch=True) if vp == "375" else {}
            ctx = self.browser.new_context(viewport=dict(width=int(vp), height=height), locale="ru-RU", **phone)
            page = self.login(ctx, login)
            start = page.url.replace(self.base, "") or "/"
            seen, todo = set(), [start] + [p for p in self.menu(page) if p != start]
            for item in todo:
                if crawl.signature(item) in seen:
                    continue
                seen.add(crawl.signature(item))
                if not ONLY or item.startswith(ONLY):
                    self.page(page, login, vp, item)
                else:
                    try:
                        page.goto(self.base + item, wait_until="load", timeout=30000)
                    except Exception:
                        continue
                for tab in self.tabs(page, []):
                    if crawl.signature(tab) not in seen and (not ONLY or tab.startswith(ONLY)):
                        seen.add(crawl.signature(tab))
                        self.page(page, login, vp, tab)
            for cid in orders_of[:2]:
                if not ONLY or "/orders".startswith(ONLY):
                    self.page(page, login, vp, "/orders/%d" % cid)
            ctx.close()


def summary(findings: list) -> str:
    """One line per (kind, element pair): the widths and pages where it is seen."""
    groups = {}
    for f in findings:
        key = (f["kind"], f.get("a") or f.get("el") or f["page"], f.get("b", ""), f.get("where", ""))
        g = groups.setdefault(key, dict(n=0, vps=set(), pages=set(), roles=set(), text=(f.get("ta", f.get("t", "")), f.get("tb", ""))))
        g["n"] += 1
        g["vps"].add(f["vp"])
        g["pages"].add(f["page"] + ("" if f["state"] == "closed" else " (открыто)"))
        g["roles"].add(f["role"])
    lines = ["# Наложения и выходы за край: %d находок, %d разных" % (len(findings), len(groups)), ""]
    for (kind, a, b, where), g in sorted(groups.items(), key=lambda kv: (kv[0][0], -kv[1]["n"])):
        pages = sorted(g["pages"])
        lines.append("- **%s** `%s`%s%s «%s»%s — %s; %s; %s" % (
            kind, a, (" × `%s`" % b) if b else "", (" за `%s`" % where) if where else "", g["text"][0],
            (" × «%s»" % g["text"][1]) if g["text"][1] else "", ",".join(sorted(g["vps"], key=int)), "/".join(sorted(g["roles"])),
            ", ".join(pages[:4]) + (" … +%d" % (len(pages) - 4) if len(pages) > 4 else "")))
    return "\n".join(lines) + "\n"


def main(out: Path) -> int:
    started = time.time()
    roles = [r for r in os.environ.get("E2E_ROLES", ",".join(ROLES)).split(",") if r]
    base, server, seeded = serve.start()
    chromium = os.environ.get("E2E_CHROMIUM") or ("/opt/pw-browsers/chromium" if Path("/opt/pw-browsers/chromium").exists() else "")
    out.mkdir(parents=True, exist_ok=True)
    audit = Audit(base, out, seeded, chromium)
    every = sorted(seeded["orders"].values())
    plan = {"owner": every, "partner1": every, "office1": every, "viewer1": every, "point1": seeded["own_orders"], "point2": [], "client1": []}
    try:
        for login in roles:
            print("role %s ..." % login, flush=True)
            audit.role(login, plan.get(login, []))
    finally:
        audit.close()
        server.shutdown()
    (out / "report.json").write_text(json.dumps(audit.findings, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "report.md").write_text(summary(audit.findings), encoding="utf-8")
    kinds = {}
    for f in audit.findings:
        kinds[f["kind"]] = kinds.get(f["kind"], 0) + 1
    print("findings %d %s, outside calls %d, %ds" % (len(audit.findings), kinds, len(serve.OUTSIDE), time.time() - started))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "shots" / "overlap"))
