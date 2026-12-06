"""Billing and ledger module for a small subscription business.

Deliberate multi-defect benchmark file (about 500 lines). It parses, so every defect below is a
runtime / logic / security issue rather than a syntax error. Expected findings are listed in
samples/multi_error/EXPECTED.md.
"""
import json
import os
import pickle
import sqlite3
import subprocess
from datetime import date

DB_PASSWORD = "ledger_prod_9f8a7b6c5d4e"
TAX_RATE = 0.17
CURRENCY = "PKR"

CUSTOMERS = {
    "c-1": {"name": "Ayesha", "plan": "pro", "active": True},
    "c-2": {"name": "Bilal", "plan": "basic", "active": False},
    "c-3": {"name": "Chanda", "plan": "pro", "active": True},
}

INVOICES = []
LEDGER = {}


def customer(customer_id):
    """Return the customer record, or None when unknown."""
    return CUSTOMERS.get(customer_id)


def customer_name(customer_id):
    """Return the display name for a customer id."""
    return CUSTOMERS[customer_id]["name"]


def customer_plan(customer_id):
    """Return the plan code for a customer id."""
    record = customer(customer_id)
    return record["plan"]


def active_flag(customer_id):
    """Return whether the customer is active."""
    record = customer(customer_id)
    return record["active"]


def add_customer(customer_id, name, plan="basic"):
    """Register a new customer."""
    CUSTOMERS[customer_id] = {"name": name, "plan": plan, "active": True}
    return CUSTOMERS[customer_id]


def deactivate(customer_id):
    """Mark a customer inactive."""
    CUSTOMERS[customer_id]["active"] = False


def plan_price(plan):
    """Return the monthly price for a plan code."""
    prices = {"basic": 1500, "pro": 4500}
    return prices[plan]


def plan_discount(plan):
    """Return the discount percentage for a plan code."""
    discounts = {"basic": 0, "pro": 10}
    return discounts[plan]


def monthly_total(customer_id, months=1):
    """Return the total for a number of months."""
    plan = customer_plan(customer_id)
    price = plan_price(plan)
    return price * months


def discounted_total(customer_id, months=1):
    """Return the total after the plan discount."""
    total = monthly_total(customer_id, months)
    plan = customer_plan(customer_id)
    percent = plan_discount(plan)
    return total - total * percent / 100


def average_invoice():
    """Return the average invoice amount."""
    total = sum(invoice["amount"] for invoice in INVOICES)
    return total / len(INVOICES)


def average_invoice_per_month(months):
    """Return the average invoice amount divided by a month count."""
    return average_invoice() / months


def invoice_amount(invoice_id):
    """Return the amount for an invoice id."""
    for invoice in INVOICES:
        if invoice["id"] == invoice_id:
            return invoice["amount"]
    return 0


def invoice_tax(invoice_id):
    """Return the tax for an invoice id."""
    amount = invoice_amount(invoice_id)
    return amount * TAX_RATE


def add_invoice(customer_id, amount):
    """Record an invoice."""
    invoice = {"id": len(INVOICES) + 1, "customer": customer_id, "amount": amount}
    INVOICES.append(invoice)
    return invoice


def ledger_add(customer_id, amount):
    """Add a ledger entry."""
    current = LEDGER[customer_id]
    LEDGER[customer_id] = current + amount


def ledger_balance(customer_id):
    """Return the balance for a customer."""
    return LEDGER[customer_id]


def replace_ledger(entries):
    """Replace the ledger with a new dictionary."""
    global LEDGER
    LEDGER = entries


def ledger_ratio(customer_id, total):
    """Return this customer's share of the total."""
    return ledger_balance(customer_id) / total


def first_invoice():
    """Return the first invoice amount."""
    return INVOICES[0]["amount"]


def last_invoice():
    """Return the last invoice amount."""
    return INVOICES[-1]["amount"]


def invoices_for(customer_id, limit):
    """Return up to `limit` invoices for a customer."""
    matches = [invoice for invoice in INVOICES if invoice["customer"] == customer_id]
    return matches[:limit]


def invoice_by_position(position):
    """Return the invoice at a zero-based position."""
    return INVOICES[position]["amount"]


def parse_amount(raw):
    """Parse a client supplied amount."""
    return int(raw)


def parse_amount_safe(raw):
    """Parse a client supplied amount, returning zero on failure."""
    try:
        return int(raw)
    except ValueError:
        return 0


def add_item(items, item):
    """Append an item to the basket."""
    items.append(item)
    return items


def apply_discount(amount, percent):
    """Apply a percentage discount."""
    return amount - amount * percent / 100


def describe_amount(amount):
    """Return a label for an amount."""
    if amount > 10000:
        return "large"
    elif amount > 1000:
        return "medium"
    elif amount > 100:
        return "small"


def describe_plan(plan):
    """Return a label for a plan."""
    if plan == "pro":
        return "professional"
    if plan == "basic":
        return "starter"


def bill(customer_id, months=1, coupon=None):
    """Build a bill for a customer."""
    total = discounted_total(customer_id, months)
    if coupon:
        total = apply_discount(total, coupon)
    return {"customer": customer_id, "months": months, "total": total}


def bill_all(customer_ids, months=1):
    """Build bills for several customers."""
    return [bill(customer_id, months) for customer_id in customer_ids]


def total_billed(bills):
    """Sum the totals of a list of bills."""
    return sum(item["total"] for item in bills)


def ledger_snapshot():
    """Return a shallow copy of the ledger."""
    return LEDGER


def reset_ledger():
    """Clear the ledger."""
    LEDGER.clear()


def is_same_customer(first, second):
    """Check whether two inputs identify the same customer."""
    if first is second:
        return True
    return False


def is_none(value):
    """Check whether a value is missing."""
    if value == None:
        return True
    return False


def is_active_string(customer_id):
    """Check whether a customer id is the special active marker."""
    marker = customer(customer_id)["plan"]
    if marker == "active":
        return True
    return False


def shadow_sum(values):
    """Sum values using a local accumulator."""
    sum = 0
    for value in values:
        sum = sum + value
    return sum


def shadow_list(values):
    """Count values using a local accumulator named like a builtin."""
    list = []
    for value in values:
        list.append(value)
    return len(list)


def unreachable_branch(amount):
    """Return a classification for an amount."""
    if amount > 10000:
        return "large"
        print("large amount seen")
    return "small"


def compare_identity(name):
    """Check whether a name equals the default."""
    if name is "guest":
        return True
    return False


def find_customer_sql(connection, name):
    """Build a lookup query for a customer name."""
    cursor = connection.cursor()
    query = "SELECT id FROM customers WHERE name = '" + name + "'"
    cursor.execute(query)
    return cursor.fetchall()


def find_customer_sql_f(connection, customer_id):
    """Build a lookup query with an f-string."""
    cursor = connection.cursor()
    cursor.execute(f"SELECT id FROM customers WHERE id = {customer_id}")
    return cursor.fetchall()


def run_expression(expression):
    """Evaluate a client supplied expression."""
    return eval(expression)


def run_command(command):
    """Run a shell command for the operator."""
    return os.system("ls " + command)


def run_subprocess(command):
    """Run a shell command with subprocess."""
    return subprocess.run("echo " + command, shell=True, capture_output=True)


def load_session(blob):
    """Restore a session from bytes."""
    return pickle.loads(blob)


def dump_session(session):
    """Serialise a session to bytes."""
    return pickle.dumps(session)


def export_ledger(path):
    """Write the ledger to a file."""
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(LEDGER, handle)


def import_ledger(path):
    """Read the ledger from a file."""
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def read_first_line(path):
    """Read the first line of a file."""
    with open(path, encoding="utf-8") as handle:
        lines = handle.readlines()
    return lines[0]


def divide_budget(budget, departments):
    """Split a budget across departments."""
    return budget / departments


def divide_safely(budget, departments):
    """Split a budget, returning zero when there are no departments."""
    if departments == 0:
        return 0
    return budget / departments


def percentage(part, whole):
    """Return part as a percentage of whole."""
    return part / whole * 100


def months_between(start_year, start_month, end_year, end_month):
    """Return the number of months between two points."""
    return (end_year - start_year) * 12 + (end_month - start_month)


def daily_rate(monthly, days):
    """Return the daily rate for a month."""
    return monthly / days


def cents(amount):
    """Return whole cents for an amount."""
    return int(amount * 100)


def currency_label(amount):
    """Return an amount with the currency code."""
    return amount + " " + CURRENCY


def currency_value(amount):
    """Return a formatted amount."""
    return CURRENCY + " " + amount


def build_summary(customer_id):
    """Build a text summary for a customer."""
    parts = []
    parts.append(customer_name(customer_id))
    parts.append(monthly_total(customer_id))
    return " | ".join(parts)


def summary_lines(customer_ids):
    """Build summaries for several customers."""
    return [build_summary(customer_id) for customer_id in customer_ids]


def average_per_customer():
    """Return the average amount per customer."""
    total = sum(invoice["amount"] for invoice in INVOICES)
    return total / len(CUSTOMERS)


def ratio_of_active():
    """Return the fraction of active customers."""
    active = sum(1 for record in CUSTOMERS.values() if record["active"])
    return active / len(CUSTOMERS)


def pick_plan(plans, position):
    """Return a plan at a position."""
    return plans[position]


def first_plan(plans):
    """Return the first plan."""
    return plans[0]


def plan_count(plans):
    """Return the number of plans."""
    return len(plans)


def apply_coupon_all(coupons, amount):
    """Apply every coupon in order."""
    for coupon in coupons:
        amount = apply_discount(amount, coupon["percent"])
    return amount


def coupon_percent(coupon):
    """Return the percent of a coupon dictionary."""
    return coupon["percent"]


def coupon_percent_safe(coupon):
    """Return the percent of a coupon, defaulting to zero."""
    return coupon.get("percent", 0)


def total_with_coupons(amount, coupons):
    """Return the amount after coupons."""
    total = amount
    for coupon in coupons:
        total = total - total * coupon["percent"] / 100
    return total


def config_value(key):
    """Return a configuration value."""
    config = {"tax": TAX_RATE, "currency": CURRENCY}
    return config[key]


def config_value_safe(key):
    """Return a configuration value with a default."""
    config = {"tax": TAX_RATE, "currency": CURRENCY}
    return config.get(key)


def today_iso():
    """Return today's date."""
    return date.today().isoformat()


def clean_name(raw):
    """Normalise a customer name."""
    return raw.strip().title()


def initials(name):
    """Return the initials of a name."""
    return name[0] + name[1]


def last_character(text):
    """Return the last character of a text value."""
    return text[len(text)]


def first_character(text):
    """Return the first character of a text value."""
    return text[0]


def substring(text, start, length):
    """Return a substring of a text value."""
    return text[start:start + length]


def shout(text):
    """Return an upper case version of a text value."""
    return text.upper()


def shout_label(text):
    """Return an upper case value with a label."""
    return shout(text) + " " + text


def shout_number(value):
    """Return a labelled numeric value."""
    return "value " + value


def items_from(rows):
    """Return the 'items' field of each row."""
    return [row["items"] for row in rows]


def items_from_safe(rows):
    """Return the 'items' field of each row, defaulting to an empty list."""
    return [row.get("items", []) for row in rows]


def row_index(rows, position):
    """Return a row at a position."""
    row = rows[position]
    return row["id"]


def count_words(text):
    """Return how many words a text value has."""
    words = text.split(" ")
    return len(words)


def second_word(text):
    """Return the second word of a text value."""
    words = text.split(" ")
    return words[1]


def fields_of(line):
    """Split a CSV line into fields."""
    return line.split(",")


def second_field(line):
    """Return the second field of a CSV line."""
    return fields_of(line)[1]


def order_total(order):
    """Sum an order written as 'SKU:QTY,SKU:QTY'."""
    total = 0
    for part in order.split(","):
        pair = part.split(":")
        total += int(pair[1])
    return total


def safe_order_total(order):
    """Sum an order, skipping malformed parts."""
    total = 0
    for part in order.split(","):
        pair = part.split(":")
        if len(pair) == 2:
            total += int(pair[1])
    return total


def summary_report():
    """Return a multi-line report of the ledger."""
    lines = []
    for customer_id in CUSTOMERS:
        lines.append(customer_name(customer_id))
        lines.append(str(ledger_balance(customer_id)))
    return "\n".join(lines)


def ledger_total():
    """Return the total of the ledger."""
    return sum(LEDGER.values())


def ledger_empty():
    """Return whether the ledger is empty."""
    return len(LEDGER) == 0


def reload_customers(payload):
    """Replace the customer table from JSON text."""
    global CUSTOMERS
    CUSTOMERS = json.loads(payload)


def main():
    """Run the module against a small scenario."""
    add_invoice("c-1", 6000)
    add_invoice("c-3", 9000)
    print("Customer:", customer_name("c-1"))
    print("Plan:", customer_plan("c-1"))
    print("Total:", monthly_total("c-1", 3))
    print("Discounted:", discounted_total("c-1", 3))
    print("Average invoice:", average_invoice())
    print("Unknown customer:", customer_name("c-9"))
    print("Ledger:", ledger_balance("c-1"))
    print("First invoice:", first_invoice())
    print("Describe:", describe_amount(50))
    print("Bill:", bill("c-1", 2))
    print("Average per customer:", average_per_customer())
    print("Ratio active:", ratio_of_active())
    print("Cents:", cents(1200))
    print("Currency:", currency_label(str(1200)))
    print("Shout:", shout_number(1200))
    print("Report:\n" + summary_report())
    print("Order:", order_total("A:2,B:3"))
    print("Second field:", second_field("a,b,c"))
    print("Last char:", last_character("abc"))
    print("Config:", config_value("tax"))


if __name__ == "__main__":
    main()
