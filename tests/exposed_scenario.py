"""Three merge requests that fail every time, only on their own branch, in a file they did not touch.

    python tests/exposed_scenario.py <empty dir> [--port 8932]

    MR   what really happened                                                        right answer
    !61  an old test changes a global and does not restore it; the new test sees it  exposed, fix the old test
    !62  the new code is the first to pass "1,299.00" to an old, broken parser       exposed, report the product bug
    !63  the MR changed what catalog.price() returns; untouched invoice.py breaks    logic: the MR broke a contract

The logs are real: pytest runs on every branch when the scenario is built.
"""

import os
import subprocess
import sys
from pathlib import Path

from shop_scenario import FOOTER, HEADER, OK, ShopScenario, create_repository, serve

BASE = {
    "src/shop/settings.py": 'CURRENCY = "USD"\n',
    "src/shop/money.py": """\
from shop import settings


def format_money(amount):
    return f"{amount:.2f} {settings.CURRENCY}"
""",
    "src/shop/price_parser.py": '''\
def parse_price(text):
    """Turn a supplier's price into a number: "15.50", "1,299.00"."""
    return float(text.strip().replace(",", "."))
''',
    "src/shop/catalog.py": """\
PRICES = {"mug": 12.5, "lamp": 40.0}


def price(name):
    return PRICES[name]
""",
    "src/shop/invoice.py": """\
from shop import catalog


def invoice_total(names):
    return sum(catalog.price(name) for name in names)
""",
    "tests/unit/test_currency.py": """\
from shop import settings
from shop.money import format_money


def test_other_currency():
    settings.CURRENCY = "EUR"
    assert format_money(3) == "3.00 EUR"
""",
    "tests/unit/test_price_parser.py": """\
from shop.price_parser import parse_price


def test_parse_price():
    assert parse_price(" 15.50 ") == 15.5
""",
    "tests/unit/test_invoice.py": """\
from shop.invoice import invoice_total


def test_invoice_total():
    assert invoice_total(["mug", "lamp"]) == 52.5
""",
    # The race of the other scenario would only add noise here.
    "tests/unit/test_token.py": """\
from shop.token import Token


def test_token_expires():
    now = [0]
    token = Token(ttl=5, clock=lambda: now[0])
    assert token.is_valid()
    now[0] = 5
    assert not token.is_valid()
""",
}

MERGE_REQUESTS = {
    61: ("Print a receipt", {
        "src/shop/receipt.py": """\
from shop.money import format_money


def receipt(lines):
    return "\\n".join(f"{name}: {format_money(amount)}" for name, amount in lines)
""",
        "tests/unit/test_receipt.py": """\
from shop.receipt import receipt


def test_receipt():
    assert receipt([("mug", 12.5)]) == "mug: 12.50 USD"
""",
    }),
    62: ("Import prices from a supplier file", {
        "src/shop/supplier_import.py": """\
from shop.price_parser import parse_price


def import_prices(rows):
    return {name: parse_price(price) for name, price in rows}
""",
        "tests/unit/test_supplier_import.py": """\
from shop.supplier_import import import_prices


def test_import_prices():
    assert import_prices([("mug", "12.50"), ("sofa", "1,299.00")]) == {"mug": 12.5, "sofa": 1299.0}
""",
    }),
    63: ("Show the currency next to catalog prices", {
        "src/shop/catalog.py": """\
PRICES = {"mug": 12.5, "lamp": 40.0}


def price(name):
    return f"{PRICES[name]:.2f} USD"
""",
        "tests/unit/test_catalog.py": """\
from shop.catalog import price


def test_price_has_currency():
    assert price("mug") == "12.50 USD"
""",
    }),
}


def git(checkout, *args):
    return subprocess.run(["git", *args], cwd=checkout, check=True, capture_output=True, text=True).stdout.strip()


def commit(checkout, files, message):
    for name, content in files.items():
        (checkout / name).write_text(content, encoding="utf-8", newline="\n")
    git(checkout, "add", *files)
    git(checkout, "commit", "-m", message)
    return git(checkout, "rev-parse", "HEAD")


def run_unit_tests(checkout):
    """The attempt (see ShopScenario) that the job would produce on the checked out commit."""
    result = subprocess.run([sys.executable, "-B", "-m", "pytest", "tests/unit", "-p", "no:cacheprovider"], cwd=checkout,
                            capture_output=True, text=True, env={**os.environ, "NO_COLOR": "1"})
    if result.returncode == 0:
        return OK
    if result.returncode != 1:
        raise RuntimeError(result.stdout + result.stderr)
    log = result.stdout.replace("\\", "/").replace(checkout.as_posix(), "/builds/acme/shop")
    return [HEADER + "$ pytest tests/unit\n" + log + FOOTER, "script_failure"]


class ExposedScenario(ShopScenario):
    def __init__(self, checkout, port=0):
        self.checkout = checkout
        super().__init__(port)

    def _build(self):
        base = commit(self.checkout, BASE, "Prices, invoices and currencies")
        git(self.checkout, "push", "origin", "master")
        for hours in (150, 100, 50, 6):
            self._pipeline(hours, "master", {"unit-tests": [run_unit_tests(self.checkout)]}, sha=base)
        for iid, (title, files) in MERGE_REQUESTS.items():
            git(self.checkout, "checkout", "--detach", "master")
            sha = commit(self.checkout, files, title)
            ref = f"refs/merge-requests/{iid}/head"
            git(self.checkout, "push", "origin", f"HEAD:{ref}")
            attempt = run_unit_tests(self.checkout)
            self._pipeline(iid - 40, ref, {"unit-tests": [attempt, attempt]}, sha=sha)
        git(self.checkout, "checkout", "master")


if __name__ == "__main__":
    serve(lambda root, port: ExposedScenario(create_repository(root), port), default_port=8932)
