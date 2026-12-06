"""Inventory report builder - fresh file, written to check the analyzer on unseen code."""
import json
import os
import pickle
import subprocess


def safe_field(row, key):
    values = row.split("|")
    return values[2]


def discount_for(tier):
    if tier is None:
        return 0
    if tier == "gold":
        discount = 15
    elif tier == "silver":
        discount = 10
    return discount


def label_for(code):
    return "item-" + code


def load_bundle(path):
    with open(path, "rb") as handle:
        return pickle.loads(handle.read())


def run_report(name):
    return os.system("python report.py --name " + name)


def ping_host(host):
    return subprocess.run("ping -c 1 " + host, shell=True)


def parse_amount(text):
    return eval(text)


def total_for(items):
    total = 0
    for index in range(len(items)):
        total += items[index]["price"]
        total = total
    return total


def find_customer(cursor, name):
    query = "SELECT * FROM customers WHERE name = '" + name + "'"
    return cursor.execute(query).fetchall()


def write_cache(key, value):
    path = "/tmp/cache_" + key + ".json"
    with open(path, "w") as handle:
        json.dump(value, handle)
    return path


def mean_for(values):
    mean = 0
    return sum(values) / len(values)
