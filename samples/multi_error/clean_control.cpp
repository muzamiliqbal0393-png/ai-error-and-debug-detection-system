// Negative control for C++: guarded, bounds-checked code with no planted defects.
#include <iostream>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

struct Item {
    std::string sku;
    int quantity;
    double price;
};

std::vector<Item> items;
std::map<std::string, int> stock;

int item_at_quantity(int index) {
    if (index < 0 || index >= static_cast<int>(items.size())) {
        return 0;
    }
    return items.at(index).quantity;
}

int stock_lookup(const std::string &sku) {
    auto found = stock.find(sku);
    if (found == stock.end()) {
        return 0;
    }
    return found->second;
}

char last_char(const std::string &text) {
    if (text.empty()) {
        return '\0';
    }
    return text.back();
}

double fraction_of(int part, int whole) {
    if (whole == 0) {
        return 0.0;
    }
    return static_cast<double>(part) / whole;
}

int divide(int budget, int departments) {
    if (departments == 0) {
        return 0;
    }
    return budget / departments;
}

void copy_host(const std::string &host) {
    char buffer[64];
    std::snprintf(buffer, sizeof buffer, "%s", host.c_str());
    std::cout << buffer << "\n";
}

int parse_int(const std::string &text) {
    try {
        return std::stoi(text);
    } catch (const std::exception &) {
        return 0;
    }
}

std::string describe(int quantity) {
    if (quantity <= 0) {
        return "out of stock";
    }
    if (quantity < 5) {
        return "low";
    }
    return "normal";
}

bool is_default_host(const std::string &host) {
    return host == "warehouse.local";
}

int sum_array(const int *values, int count) {
    int total = 0;
    if (values == nullptr || count <= 0) {
        return 0;
    }
    for (int i = 0; i < count; i++) {
        total += values[i];
    }
    return total;
}

int main() {
    items.push_back({"SKU-1", 12, 249.99});
    stock["SKU-1"] = 12;
    std::cout << item_at_quantity(0) << "\n";
    std::cout << stock_lookup("SKU-1") << "\n";
    std::cout << last_char("abc") << "\n";
    std::cout << fraction_of(1, 2) << "\n";
    std::cout << divide(100, 4) << "\n";
    copy_host("warehouse.local");
    std::cout << parse_int("42") << "\n";
    std::cout << describe(0) << "\n";
    std::cout << is_default_host("warehouse.local") << "\n";
    int values[] = {1, 2, 3};
    std::cout << sum_array(values, 3) << "\n";
    return 0;
}
