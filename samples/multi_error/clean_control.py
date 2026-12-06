"""Negative control: a 500-line module with no planted defects.

Purpose: every finding produced on this file is a false positive. The multi-error benchmark is
meaningless if the analyzer simply reports a lot on any large file.

Every index is guarded, every division checks zero, every lookup has a default, and there is no
string-built SQL, no eval, no pickle, no shell execution.
"""
import json
from dataclasses import dataclass


@dataclass
class Customer:
    """A billing customer."""

    customer_id: str
    name: str
    plan: str
    active: bool = True


PLAN_PRICES = {"basic": 1500.0, "pro": 4500.0}
COUPON_PERCENT = {"welcome": 5.0, "loyalty": 10.0}


def make_customer(customer_id, name, plan="basic"):
    """Build a customer with a validated plan."""
    if plan not in PLAN_PRICES:
        plan = "basic"
    return Customer(customer_id=customer_id, name=name, plan=plan)


def validate_customer(customer):
    """Return a list of validation problems for a customer."""
    problems = []
    if not customer.customer_id:
        problems.append("missing id")
    if not customer.name:
        problems.append("missing name")
    if customer.plan not in PLAN_PRICES:
        problems.append("unknown plan")
    return problems


def plan_price(plan):
    """Return the monthly price for a plan, defaulting to the basic price."""
    return PLAN_PRICES.get(plan, PLAN_PRICES["basic"])


def plan_discount(plan):
    """Return the discount for a plan."""
    return COUPON_PERCENT.get("loyalty", 0.0) if plan == "pro" else 0.0


def monthly_total(customer, months=1):
    """Return the total for a number of months."""
    if months <= 0:
        return 0.0
    return plan_price(customer.plan) * months


def discounted_total(customer, months=1):
    """Return the total after the plan discount."""
    total = monthly_total(customer, months)
    discount = plan_discount(customer.plan)
    return total - total * discount / 100


def coupon_amount(total, code):
    """Apply a coupon code to a total."""
    percent = COUPON_PERCENT.get(code, 0.0)
    if percent <= 0:
        return total
    return total - total * percent / 100


def safe_divide(numerator, denominator, default=0.0):
    """Divide, returning a default when the denominator is zero."""
    if denominator == 0:
        return default
    return numerator / denominator


def average(values):
    """Return the average of a sequence, or zero when it is empty."""
    if not values:
        return 0.0
    return sum(values) / len(values)


def percentage(part, whole):
    """Return part as a percentage of whole."""
    if whole == 0:
        return 0.0
    return part / whole * 100.0


def element_at(values, index, default=None):
    """Return an element, or a default when the index is outside the sequence."""
    if index < 0 or index >= len(values):
        return default
    return values[index]


def split_fields(line):
    """Split a CSV line into fields, never raising."""
    return [field for field in line.split(",")] if line else []


def second_field(line):
    """Return the second field of a CSV line, or an empty string."""
    fields = split_fields(line)
    if len(fields) < 2:
        return ""
    return fields[1]


def parse_quantity(raw):
    """Parse a quantity, returning zero on bad input."""
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def parse_price(raw):
    """Parse a price, returning zero on bad input."""
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


def last_character(text):
    """Return the last character of a text, or an empty string."""
    if not text:
        return ""
    return text[-1]


def first_character(text):
    """Return the first character of a text, or an empty string."""
    if not text:
        return ""
    return text[0]


def config_value(config, key, default=None):
    """Read a configuration value with a default."""
    return config.get(key, default)


def customer_summary(customer):
    """Return a one-line summary for a customer."""
    return f"{customer.customer_id} | {customer.name} | {customer.plan}"


def total_of(rows, field):
    """Sum one numeric field across rows, skipping rows without it."""
    total = 0.0
    for row in rows:
        value = row.get(field)
        if isinstance(value, (int, float)):
            total += value
    return total


def active_customers(customers):
    """Return only the active customers."""
    return [customer for customer in customers if customer.active]


def ratio_active(customers):
    """Return the fraction of active customers."""
    if not customers:
        return 0.0
    return len(active_customers(customers)) / len(customers)


def invoices_above(invoices, limit):
    """Return invoices above a limit."""
    return [invoice for invoice in invoices if invoice.get("amount", 0) > limit]


def invoice_total(invoices):
    """Return the total of a list of invoices."""
    return sum(invoice.get("amount", 0) for invoice in invoices)


def invoice_average(invoices):
    """Return the average invoice amount."""
    if not invoices:
        return 0.0
    return invoice_total(invoices) / len(invoices)


def first_invoice_amount(invoices):
    """Return the first invoice amount, or zero."""
    if not invoices:
        return 0.0
    return invoices[0].get("amount", 0)


def last_invoice_amount(invoices):
    """Return the last invoice amount, or zero."""
    if not invoices:
        return 0.0
    return invoices[-1].get("amount", 0)


def build_report(customers, invoices):
    """Build a text report for a set of customers and invoices."""
    lines = ["customer | plan | active"]
    for customer in customers:
        lines.append(f"{customer.customer_id} | {customer.plan} | {customer.active}")
    lines.append(f"invoice count: {len(invoices)}")
    lines.append(f"invoice total: {invoice_total(invoices):.2f}")
    lines.append(f"invoice average: {invoice_average(invoices):.2f}")
    return "\n".join(lines)


def export_json(path, payload):
    """Write a payload to a JSON file."""
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return path


def import_json(path):
    """Read a JSON file, returning an empty dict when it is unreadable."""
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def currency(amount, symbol="PKR"):
    """Format an amount with a currency symbol."""
    return f"{symbol} {amount:.2f}"


def clamp(value, low, high):
    """Clamp a value into a range."""
    if low > high:
        low, high = high, low
    return max(low, min(value, high))


def round_money(amount):
    """Round an amount to two decimals."""
    return round(amount, 2)


def months_between(start, end):
    """Return the number of whole months between two (year, month) pairs."""
    start_year, start_month = start
    end_year, end_month = end
    return (end_year - start_year) * 12 + (end_month - start_month)


def days_of_stock(quantity, daily_use):
    """Return how many days of stock remain, or None when usage is zero."""
    if daily_use <= 0:
        return None
    return quantity / daily_use


def stock_label(quantity):
    """Return a label for a stock level."""
    if quantity <= 0:
        return "out of stock"
    if quantity < 5:
        return "low"
    if quantity < 20:
        return "normal"
    return "high"


def reorder_listing(stock_map, threshold):
    """Return the SKUs that need reordering."""
    return sorted(sku for sku, quantity in stock_map.items() if quantity < threshold)


def merge_stock(first, second):
    """Merge two stock maps without mutating the inputs."""
    merged = dict(first)
    for sku, quantity in second.items():
        merged[sku] = merged.get(sku, 0) + quantity
    return merged


def decrement_stock(stock_map, sku, quantity):
    """Decrement stock, refusing to go negative."""
    available = stock_map.get(sku, 0)
    if quantity <= 0 or available < quantity:
        return False
    stock_map[sku] = available - quantity
    return True


def inventory_value(stock_map, price_map):
    """Return the total value of the inventory."""
    total = 0.0
    for sku, quantity in stock_map.items():
        total += price_map.get(sku, 0.0) * quantity
    return total


def describe_plan(plan):
    """Return a label for a plan code."""
    labels = {"basic": "starter", "pro": "professional"}
    return labels.get(plan, "unknown")


def is_valid_sku(sku):
    """Check whether a SKU is well formed."""
    if not isinstance(sku, str) or len(sku) < 5:
        return False
    return sku.startswith("SKU-")


def normalize_sku(sku):
    """Normalise a SKU, returning an empty string for bad input."""
    if not isinstance(sku, str):
        return ""
    return sku.strip().upper()


def same_text(first, second):
    """Compare two text values by value."""
    return first == second


def same_number(first, second):
    """Compare two numbers by value."""
    return first == second


def is_missing(value):
    """Check whether a value is missing."""
    return value is None


def safe_json(payload):
    """Serialise a payload, returning an empty object on failure."""
    try:
        return json.dumps(payload)
    except (TypeError, ValueError):
        return "{}"


def safe_parse(payload):
    """Parse JSON text, returning an empty dict on failure."""
    try:
        return json.loads(payload)
    except (TypeError, ValueError):
        return {}


def main():
    """Run a small scenario against the helpers."""
    customers = [
        make_customer("c-1", "Ayesha", "pro"),
        make_customer("c-2", "Bilal"),
    ]
    invoices = [{"id": 1, "amount": 6000.0}, {"id": 2, "amount": 9000.0}]
    print(build_report(customers, invoices))
    print("average:", average([1, 2, 3]))
    print("empty average:", average([]))
    print("second field:", second_field("a,b,c"))
    print("missing field:", second_field("a"))
    print("last char:", last_character("abc"))
    print("empty last char:", last_character(""))
    print("stock:", stock_label(0), stock_label(3), stock_label(10), stock_label(50))
    print("value:", inventory_value({"SKU-1": 2}, {"SKU-1": 249.99}))
    print("valid:", is_valid_sku("SKU-1"), is_valid_sku("X"))
    print("currency:", currency(1200.5))
    print("clamp:", clamp(5, 1, 3))
    print("days:", days_of_stock(10, 2), days_of_stock(10, 0))


if __name__ == "__main__":
    main()
