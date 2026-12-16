"""Writes the synthetic master data (cap/db/data/*.csv) and the mail corpus (data/mails.jsonl).

Deterministic: running it again produces the same bytes; CI checks this with git diff.
All companies, addresses and mail texts are invented. Orders above the approval limit
(2,000 EUR net, enforced by the ERP) go to a reviewer; expect.review says what the simulated
reviewer decides (a few large orders are rejected, e.g. quantities far above the usual).
"""

from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPROVAL_LIMIT = 2000.0

CUSTOMERS = [
    ("C100", "Hansa Kaeltetechnik GmbH", "Hamburg", "Kuehlhausweg 4, 21107 Hamburg", "einkauf@hansa-kaelte.example", "Jana Petersen"),
    ("C200", "Bergmann Elektro KG", "Muenchen", "Schaltwerkstrasse 11, 81249 Muenchen", "bestellung@bergmann-elektro.example", "Tobias Huber"),
    ("C300", "Rhein-Sanitaer AG", "Koeln", "Am Rohrlager 23, 51149 Koeln", "purchasing@rhein-sanitaer.example", "Mehmet Yilmaz"),
    ("C400", "Ostsee Marine Service GmbH", "Kiel", "Werftkai 8, 24143 Kiel", "info@ostsee-marine.example", "Kai Jensen"),
    ("C500", "Weser Haustechnik GmbH", "Bremen", "Hafenstrasse 31, 28217 Bremen", "einkauf@weser-haustechnik.example", "Anna Lange"),
    ("C600", "Allgaeu Waerme GmbH", "Kempten", "Schmiedgasse 2, 87435 Kempten", "auftrag@allgaeu-waerme.example", "Lukas Rauch"),
]

PRODUCTS = [
    ("P-100", "Kupferrohr 15 mm, 5 m Stange", "Kupferrohr halbhart, 15 x 1 mm, Stangenlaenge 5 m.", "ST", "18.40", 5000, ["Kupferrohr 15 mm", "Cu-Rohr 15x1", "15er Kupferrohr"]),
    ("P-110", "Kupferrohr 22 mm, 5 m Stange", "Kupferrohr halbhart, 22 x 1 mm, Stangenlaenge 5 m.", "ST", "27.90", 4000, ["Kupferrohr 22 mm", "Cu-Rohr 22x1", "22er Kupferrohr"]),
    ("P-200", "Pressfitting Bogen 90 Grad 15 mm, 10er Pack", "Pressfitting Kupfer, Bogen 90 Grad, 15 mm, Beutel mit 10 Stueck.", "PAK", "21.50", 3000, ["Pressbogen 90 Grad 15 mm (10er)", "Bogen 90 Grad 15 mm Press, Pack", "Pressfitting Bogen 15"]),
    ("P-240", "Kugelhahn DN25 Messing", "Kugelhahn DN25, Messing vernickelt, PN40.", "ST", "34.80", 2000, ["Kugelhahn DN25", "Kugelhahn 1 Zoll Messing", "KH DN25"]),
    ("P-300", "Isolierschlauch 22 mm, 2 m", "Kautschuk-Isolierschlauch fuer Rohr 22 mm, Wandstaerke 13 mm.", "ST", "6.90", 8000, ["Isolierung 22 mm", "Isolierschlauch 22er", "Kautschukisolierung 22 mm"]),
    ("P-400", "Umwaelzpumpe 25-60", "Hocheffizienz-Umwaelzpumpe, Anschluss 1 1/2 Zoll, 180 mm.", "ST", "189.00", 150, ["Umwaelzpumpe 25-60", "Heizungspumpe 25/60", "Pumpe 25-60 180 mm"]),
    ("P-500", "Kaeltemittel R290, 5 kg", "Propan-Kaeltemittel R290 in Mehrwegflasche, 5 kg.", "FL", "96.00", 400, ["R290 5 kg", "Kaeltemittel R290 Flasche", "Propan R290, 5-kg-Flasche"]),
    ("P-600", "Ausdehnungsgefaess 25 l", "Membran-Ausdehnungsgefaess fuer Heizung, 25 Liter, 1,5 bar Vordruck.", "ST", "48.50", 600, ["MAG 25 Liter", "Ausdehnungsgefaess 25 l", "Membranausdehnungsgefaess 25"]),
]

QUESTIONS = [
    ("Lieferzeit Umwaelzpumpen", "koennen Sie mir sagen, wie lange die Lieferzeit fuer die Umwaelzpumpe 25-60 aktuell ist? Wir planen ein Projekt im Januar."),
    ("Frage zu R290", "liefern Sie das Kaeltemittel R290 auch in 11-kg-Flaschen? Im Katalog sehe ich nur 5 kg."),
    ("Rechnungsadresse", "bitte teilen Sie mir mit, an welche Adresse wir kuenftig Reklamationen schicken sollen."),
    ("Preis Kupferrohr", "gilt der Preis fuer Kupferrohr 22 mm auch bei Abnahme von 500 Stangen, oder gibt es Staffelpreise?"),
    ("Isolierung Wandstaerke", "gibt es den Isolierschlauch fuer 22 mm auch mit 9 mm Wandstaerke?"),
    ("Oeffnungszeiten Abholung", "bis wann kann man bei Ihnen am Freitag Ware abholen?"),
]

GREETINGS = ["Guten Tag,", "Hallo,", "Sehr geehrte Damen und Herren,", "Moin,"]
CLOSINGS = ["Mit freundlichen Gruessen", "Viele Gruesse", "Danke und Gruss", "Beste Gruesse"]
INTROS = ["bitte liefern Sie:", "wir bestellen hiermit:", "bitte folgende Positionen liefern:", "anbei unsere Bestellung:"]

N_ORDERS = 30
N_REJECT = 4


def write_csv(path: Path, header: str, rows: list[tuple]) -> None:
    path.write_text(header + "\n" + "".join(";".join(str(c) for c in r) + "\n" for r in rows), encoding="utf-8")


def main() -> None:
    rnd = random.Random(20261216)
    data = ROOT / "cap" / "db" / "data"
    data.mkdir(parents=True, exist_ok=True)
    write_csv(data / "desk-Customers.csv", "ID;name;city;deliveryAddress", [c[:4] for c in CUSTOMERS])
    write_csv(data / "desk-Contacts.csv", "email;customer_ID", [(c[4], c[0]) for c in CUSTOMERS])
    write_csv(data / "desk-Products.csv", "ID;name;description;unit;listPrice;stock", [p[:6] for p in PRODUCTS])
    price = {p[0]: float(p[4]) for p in PRODUCTS}

    mails = []
    kinds = ["order"] * N_ORDERS + ["question"] * len(QUESTIONS)
    rnd.shuffle(kinds)
    q = 0
    rejects = 0
    for i, kind in enumerate(kinds, start=1):
        cust = rnd.choice(CUSTOMERS)
        mid = f"<m{i:03d}.{cust[0].lower()}@mail.example>"
        greet, close = rnd.choice(GREETINGS), rnd.choice(CLOSINGS)
        if kind == "order":
            n_items = rnd.choice([1, 1, 2, 2, 3])
            prods = rnd.sample(PRODUCTS, n_items)
            big = rnd.random() < 0.55
            items = {p[0]: rnd.choice([40, 50, 60, 80, 100] if big else [2, 4, 5, 6, 10, 12]) for p in prods}
            net = round(sum(price[k] * v for k, v in items.items()), 2)
            ref = f"PO-{cust[0][1:]}-{rnd.randint(1000, 9999)}" if rnd.random() < 0.75 else ""
            lines = []
            for p in prods:
                alias = rnd.choice(p[6])
                with_id = rnd.random() < 0.4
                lines.append(f"- {items[p[0]]} x {alias}" + (f" ({p[0]})" if with_id else ""))
            subject = f"Bestellung {ref}" if ref else "Bestellung"
            ref_line = f"unsere Bestellung {ref}, " if ref else ""
            body = (f"{greet}\n\n{ref_line}{rnd.choice(INTROS)}\n\n" + "\n".join(lines)
                    + f"\n\nLieferung an die bekannte Adresse.\n\n{close}\n{cust[5]}, {cust[1]}")
            review = None
            if net > APPROVAL_LIMIT:
                review = "approve"
                if rejects < N_REJECT and rnd.random() < 0.35:
                    review = "reject"
                    rejects += 1
            expect = {"intent": "order", "customer": cust[0], "reference": ref, "items": items, "net": net,
                      "review": review}
        else:
            subject, text = QUESTIONS[q]
            q += 1
            body = f"{greet}\n\n{text}\n\n{close}\n{cust[5]}, {cust[1]}"
            expect = {"intent": "question", "customer": cust[0], "review": None}
        mails.append({"id": f"M{i:03d}", "message_id": mid, "from": cust[4], "date": "2026-12-16",
                      "subject": subject, "body": body, "expect": expect})

    out = ROOT / "data" / "mails.jsonl"
    out.parent.mkdir(exist_ok=True)
    out.write_text("".join(json.dumps(m, ensure_ascii=True, sort_keys=True) + "\n" for m in mails), encoding="utf-8")
    n_rev = sum(1 for m in mails if m["expect"]["review"])
    print(f"{len(mails)} mails ({N_ORDERS} orders, {len(QUESTIONS)} questions; {n_rev} need approval, {rejects} rejected) -> {out}")


if __name__ == "__main__":
    main()
