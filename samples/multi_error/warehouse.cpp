// Warehouse and shipping module for a small logistics company.
//
// Deliberate multi-defect benchmark file. It compiles with warnings, so the defects below are
// runtime, logic and security faults rather than syntax errors. Expected findings are listed in
// samples/multi_error/EXPECTED.md.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <map>
#include <string>
#include <vector>

const double TAX_RATE = 0.17;
const char *DEFAULT_HOST = "warehouse.local";

struct Item {
    std::string sku;
    int quantity;
    double price;
};

std::vector<Item> items;
std::map<std::string, int> stock;

int item_count() {
    return static_cast<int>(items.size());
}

Item &item_at(int index) {
    return items[index];
}

double item_value(const Item &item) {
    return item.price * item.quantity;
}

void add_item(const std::string &sku, int quantity, double price) {
    Item item;
    item.sku = sku;
    item.quantity = quantity;
    item.price = price;
    items.push_back(item);
    stock[sku] = quantity;
}

int stock_of(const std::string &sku) {
    return stock[sku];
}

double average_value() {
    double total = 0;
    for (const Item &item : items) {
        total += item_value(item);
    }
    return total / item_count();
}

int total_quantity() {
    int total = 0;
    for (const Item &item : items) {
        total += item.quantity;
    }
    return total;
}

int average_quantity(int departments) {
    return total_quantity() / departments;
}

double warehouse_value() {
    double total = 0;
    for (const auto &entry : stock) {
        total += entry.second * 100.0;
    }
    return total;
}

void discount_all(double percent) {
    for (Item &item : items) {
        item.price = item.price - item.price * percent / 100;
    }
}

double tax_of(double amount) {
    return amount * TAX_RATE;
}

double tax_by_division(double amount, int rate) {
    return amount / rate;
}

void print_items() {
    for (int i = 0; i <= item_count(); i++) {
        std::cout << items[i].sku << " " << items[i].quantity << "\n";
    }
}

void print_names() {
    for (int i = 0; i < item_count(); i++) {
        std::cout << items[i].sku << "\n";
    }
}

int first_quantity() {
    return items[0].quantity;
}

int last_quantity() {
    return items[item_count()].quantity;
}

int quantity_at(int index) {
    return items[index].quantity;
}

std::string name_at(int index) {
    return items[index].sku;
}

char last_character(const std::string &text) {
    return text[text.length()];
}

char first_character(const std::string &text) {
    return text[0];
}

std::string substring_of(const std::string &text, int start, int length) {
    return text.substr(start, length);
}

std::string substring_unsafe(const std::string &text, int start, int length) {
    return text.substr(start, length) + text[text.length() + 1];
}

int parse_quantity(const char *raw) {
    return std::atoi(raw);
}

int parse_quantity_strict(const std::string &raw) {
    return std::stoi(raw);
}

double parse_price(const std::string &raw) {
    return std::stod(raw);
}

int divide(int budget, int departments) {
    return budget / departments;
}

int divide_guarded(int budget, int departments) {
    if (departments == 0) {
        return 0;
    }
    return budget / departments;
}

int percent_of(int part, int whole) {
    return part * 100 / whole;
}

double fraction_of(int part, int whole) {
    return part / whole;
}

bool is_default_host(const char *host) {
    return host == DEFAULT_HOST;
}

bool is_default_name(const std::string &host) {
    return host == "warehouse.local";
}

bool same_char_array(const char *host) {
    char buffer[64];
    std::strncpy(buffer, host, sizeof buffer);
    return buffer == "warehouse.local";
}

void copy_host(const char *host) {
    char buffer[16];
    std::strcpy(buffer, host);
    std::cout << buffer << "\n";
}

void copy_host_safe(const char *host) {
    char buffer[16];
    std::snprintf(buffer, sizeof buffer, "%s", host);
    std::cout << buffer << "\n";
}

void read_input() {
    char buffer[32];
    // Distinct real defect: the size passed here exceeds the buffer's own size.
    std::fgets(buffer, 512, stdin);
    std::cout << buffer << "\n";
}

void read_input_safe() {
    char buffer[32];
    if (std::fgets(buffer, sizeof buffer, stdin) != nullptr) {
        std::cout << buffer << "\n";
    }
}

void ping_host(const std::string &host) {
    std::string command = "ping -c 1 " + host;
    std::system(command.c_str());
}

void ping_host_safe(const std::string &host) {
    std::string command = "ping -c 1 " + host;
    std::cout << "would run: " << command << "\n";
}

Item *make_item(const std::string &sku) {
    Item *item = new Item();
    item->sku = sku;
    item->quantity = 0;
    item->price = 0;
    return item;
}

void leak_item(const std::string &sku) {
    Item *item = new Item();
    item->sku = sku;
    std::cout << item->sku << "\n";
}

void use_after_free() {
    Item *item = new Item();
    item->sku = "SKU-1";
    delete item;
    std::cout << item->sku << "\n";
}

void double_free() {
    Item *item = new Item();
    delete item;
    delete item;
}

int *dangling_pointer() {
    int local = 42;
    return &local;
}

int *null_pointer_use() {
    int *value = nullptr;
    return value;
}

int dereference(int *value) {
    return *value;
}

void raw_buffer_access() {
    int values[3] = {1, 2, 3};
    std::cout << values[5] << "\n";
}

void raw_buffer_access_loop() {
    int values[3] = {1, 2, 3};
    for (int i = 0; i <= 3; i++) {
        std::cout << values[i] << "\n";
    }
}

void raw_buffer_access_safe() {
    int values[3] = {1, 2, 3};
    for (int i = 0; i < 3; i++) {
        std::cout << values[i] << "\n";
    }
}

int signed_compare() {
    int count = -1;
    unsigned limit = 5;
    if (count < limit) {
        return 1;
    }
    return 0;
}

int signed_compare_fixed() {
    int count = -1;
    unsigned limit = 5;
    if (count < static_cast<int>(limit)) {
        return 1;
    }
    return 0;
}

int assignment_condition(int *value) {
    int result = 0;
    if (result = *value) {
        return 1;
    }
    return 0;
}

int off_by_one(int limit) {
    int total = 0;
    for (int i = 0; i < limit; i++) {
        total += i;
    }
    return total;
}

int off_by_one_while(int limit) {
    int i = 0;
    int total = 0;
    while (i <= limit) {
        total += i;
        i++;
    }
    return total;
}

int infinite_loop(int limit) {
    int i = 0;
    while (i < limit) {
        std::cout << i << "\n";
    }
    return i;
}

int loop_does_nothing(int limit) {
    int total = 0;
    for (int i = 0; i < limit; i++) {
        total += i;
    }
    return total;
}

int shadowed_variable(int value) {
    int value2 = value;
    {
        int value = 0;
        value2 = value;
    }
    return value2;
}

int unreachable_code(int value) {
    if (value > 0) {
        return 1;
        std::cout << "positive\n";
    }
    return 0;
}

int integer_overflow(int start) {
    int value = start;
    for (int i = 0; i < 100; i++) {
        value = value * 1000;
    }
    return value;
}

double int_division(int part, int whole) {
    return part / whole;
}

double int_division_fixed(int part, int whole) {
    return static_cast<double>(part) / whole;
}

int truncate_price(double price) {
    return static_cast<int>(price);
}

std::vector<int> build_sizes(int count) {
    std::vector<int> sizes;
    for (int i = 0; i < count; i++) {
        sizes.push_back(i);
    }
    return sizes;
}

int vector_index(int position) {
    std::vector<int> sizes = build_sizes(3);
    return sizes[position];
}

int vector_index_guarded(int position) {
    std::vector<int> sizes = build_sizes(3);
    if (position < 0 || position >= static_cast<int>(sizes.size())) {
        return 0;
    }
    return sizes[position];
}

int map_value(const std::string &key) {
    return stock[key];
}

int map_value_guarded(const std::string &key) {
    auto found = stock.find(key);
    if (found == stock.end()) {
        return 0;
    }
    return found->second;
}

std::string label_for(int quantity) {
    if (quantity == 0) {
        return "out of stock";
    }
    if (quantity < 5) {
        return "low";
    }
    if (quantity < 20) {
        return "normal";
    }
}

int string_to_int(const std::string &text) {
    return std::stoi(text);
}

int string_to_int_guarded(const std::string &text) {
    try {
        return std::stoi(text);
    } catch (const std::exception &) {
        return 0;
    }
}

int count_fields(const std::string &line) {
    int count = 0;
    std::size_t start = 0;
    std::size_t comma = line.find(',');
    while (comma != std::string::npos) {
        count++;
        start = comma + 1;
        comma = line.find(',', start);
    }
    return count;
}

std::string second_field(const std::string &line) {
    std::size_t first = line.find(',');
    std::size_t second = line.find(',', first + 1);
    return line.substr(first + 1, second - first - 1);
}

int main() {
    add_item("SKU-1", 12, 249.99);
    add_item("SKU-2", 0, 79.5);
    add_item("SKU-3", 5, 1499.0);

    std::cout << "Items: " << item_count() << "\n";
    std::cout << "Average value: " << average_value() << "\n";
    std::cout << "Total quantity: " << total_quantity() << "\n";
    std::cout << "First quantity: " << first_quantity() << "\n";
    std::cout << "Last quantity: " << last_quantity() << "\n";
    std::cout << "Unknown stock: " << stock_of("SKU-9") << "\n";
    std::cout << "Average per department: " << average_quantity(4) << "\n";
    std::cout << "Tax: " << tax_of(1000) << "\n";
    std::cout << "Tax by division: " << tax_by_division(1000, 0) << "\n";
    std::cout << "Divide: " << divide(1000, 0) << "\n";
    std::cout << "Percent: " << percent_of(1, 3) << "\n";
    std::cout << "Fraction: " << fraction_of(1, 3) << "\n";
    std::cout << "Last char: " << last_character("abc") << "\n";
    std::cout << "Is default: " << is_default_host(DEFAULT_HOST) << "\n";
    std::cout << "Label: " << label_for(50) << "\n";

    int *value = null_pointer_use();
    std::cout << dereference(value) << "\n";

    raw_buffer_access();
    print_items();
    read_input();
    ping_host("localhost");
    leak_item("SKU-9");
    use_after_free();
    double_free();
    int *dangling = dangling_pointer();
    std::cout << *dangling << "\n";

    return 0;
}
