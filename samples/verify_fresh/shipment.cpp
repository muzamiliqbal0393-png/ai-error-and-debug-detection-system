#include <cstring>
#include <iostream>
#include <vector>

struct Parcel {
    int weight;
    int value;
};

int parcel_at(std::vector<Parcel> &parcels, int index) {
    return parcels[index].weight;
}

int average_weight(int total, int count) {
    return total / count;
}

void copy_carrier(char *buffer, const char *carrier) {
    strcpy(buffer, carrier);
}

int *find_parcel(std::vector<Parcel> &parcels, int id) {
    for (int i = 0; i < 5; i++) {
        if (parcels[i].value == id) {
            return &parcels[i].value;
        }
    }
    return nullptr;
}

int dereference_parcel(Parcel *parcel) {
    Parcel *alias = parcel;
    return alias->weight;
}

int compare_counts(int a, unsigned int b) {
    if (a < b) {
        return 1;
    }
    return 0;
}

void ship(const std::string &carrier) {
    std::string command = "scp parcel.tar " + carrier + ":/inbox/";
    system(command.c_str());
}

int buffer_read() {
    char buffer[16];
    int value = 0;
    std::cout << buffer << std::endl;
    return value;
}

int sum_values(std::vector<int> &values) {
    int total = 0;
    for (std::size_t i = 0; i <= values.size(); i++) {
        total += values[i];
    }
    return total;
}
