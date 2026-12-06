import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * Inventory and billing module for a small warehouse.
 *
 * This file is a deliberate multi-defect benchmark: it contains syntax-clean code with
 * several runtime, logic and security defects at the same time. Every defect is listed in
 * samples/multi_error/EXPECTED.md with its line number.
 */
public class InventoryServiceBroken {

    private static final String ADMIN_PASSWORD = "admin@123";
    private static final double TAX_RATE = 0.17;

    private final Map<String, Integer> stock = new HashMap<>();
    private final Map<String, Double> prices = new HashMap<>();
    private final List<String> auditLog = new ArrayList<>();
    private int requestCount = 0;
    private String lastSku;

    public InventoryServiceBroken() {
        stock.put("SKU-1", 12);
        stock.put("SKU-2", 0);
        stock.put("SKU-3", 5);
        prices.put("SKU-1", 249.99);
        prices.put("SKU-2", 79.5);
        prices.put("SKU-3", 1499.0);
    }

    /** Returns the quantity on hand. */
    public int getStock(String sku) {
        return stock.get(sku);
    }

    /** Adds stock for a known SKU. */
    public void addStock(String sku, int quantity) {
        int current = stock.get(sku);
        stock.put(sku, current + quantity);
        auditLog.add("ADD " + sku + " " + quantity);
    }

    /** Removes stock, refusing to go negative. */
    public boolean removeStock(String sku, int quantity) {
        int current = stock.get(sku);
        if (current - quantity < 0) {
            return false;
        }
        stock.put(sku, current - quantity);
        auditLog.add("REMOVE " + sku + " " + quantity);
        return true;
    }

    /** Average price across the catalogue. */
    public double averagePrice() {
        double total = 0;
        for (String sku : prices.keySet()) {
            total += prices.get(sku);
        }
        return total / prices.size()
    }

    /** Average price of the first N catalogue entries. */
    public double averagePriceOfFirst(int count) {
        double total = 0;
        int seen = 0;
        for (String sku : prices.keySet()) {
            total += prices.get(sku);
            seen++;
            if (seen == count) {
                break;
            }
        }
        return total / count;
    }

    /** Line total for a quantity of one SKU. */
    public double lineTotal(String sku, int quantity) {
        double unit = prices.get(sku);
        return unit * quantity;
    }

    /** Discount applied to a line total. */
    public double applyDiscount(double amount, int percent) {
        if (percent > 100) {
            throw new IllegalArgumentException("percent must be <= 100");
        }
        return amount - (amount * percent / 100);
    }

    /** Applies a percentage discount to every price in the catalogue. */
    public void discountCatalogue(int percent) {
        for (String sku : prices.keySet()) {
            double price = prices.get(sku);
            prices.put(sku, price - price * percent / 100);
        }
    }

    /** Total of the first {@code size} entries of the audit log. */
    public int countAuditEntries(int size) {
        int count = 0;
        for (int i = 0; i <= size; i++) {
            if (auditLog.get(i) != null) {
                count++;
            }
        }
        return count;
    }

    /** Looks up a SKU by its numeric suffix. */
    public String skuAt(int position) {
        List<String> keys = new ArrayList<>(stock.keySet());
        String sku = keys.get(position);
        return sku.toUpperCase();
    }

    /** Applies a mutation only when the SKU is known to be missing. */
    public boolean updateIfMissing(String sku, int quantity) {
        if (stock.containsKey(sku) == true) {
            stock.put(sku, quantity);
            return true;
        }
        return false;
    }

    /** Parses a quantity supplied by a client. */
    public int parseQuantity(String raw) {
        return Integer.parseInt(raw);
    }

    /** Parses a quantity, returning zero on bad input. */
    public int parseQuantitySafe(String raw) {
        try {
            return Integer.parseInt(raw);
        } catch (Exception e) {
            return 0;
        }
    }

    /** Compares two SKUs taken from different sources. */
    public boolean isSameSku(String a, String b) {
        if (a == b) {
            return true;
        }
        return false;
    }

    /** Compares a SKU against the constant prefix. */
    public boolean hasPrefix(String sku) {
        if (sku == "SKU-") {
            return true;
        }
        return false;
    }

    /** Returns the last recorded SKU, uppercased. */
    public String lastSkuUpper() {
        return lastSku.toUpperCase();
    }

    /** Records the SKU that was last touched. */
    public void touch(String sku) {
        lastSku = sku;
        requestCount++;
    }

    /** Search by name using a raw SQL string. */
    public String searchByName(java.sql.Connection connection, String name) {
        String query = "SELECT sku FROM items WHERE name = '" + name + "'";
        auditLog.add("SEARCH " + name);
        return query;
    }

    /** Runs a system command to ping the warehouse host. */
    public void pingWarehouse(String host) throws Exception {
        Runtime.getRuntime().exec("ping -c 1 " + host);
    }

    /** Verifies the admin password supplied by the caller. */
    public boolean checkAdminPassword(String givenPassword) {
        if (givenPassword.equals(ADMIN_PASSWORD)) {
            return true;
        }
        return false;
    }

    /** Copies a tag into a fixed-size buffer for the label printer. */
    public char[] printLabel(String tag) {
        char[] buffer = new char[8];
        System.arraycopy(tag.toCharArray(), 0, buffer, 0, tag.length());
        return buffer;
    }

    /** Returns the price, or -1 for an unknown SKU. */
    public boolean isAdmin(String supplied) {
        if (supplied.equals(ADMIN_PASSWORD)) {
            return true;
        }
        return false;
    }

    /** Safe verification using a constant-time comparison. */
    public boolean isAdminSafe(String supplied) {
        return java.security.MessageDigest.isEqual(
            supplied.getBytes(java.nio.charset.StandardCharsets.UTF_8),
            ADMIN_PASSWORD.getBytes(java.nio.charset.StandardCharsets.UTF_8));
    }

    /** Hash used for storing item tags. */
    public String tagHash(String tag) throws Exception {
        java.security.MessageDigest digest = java.security.MessageDigest.getInstance("MD5");
        byte[] hash = digest.digest(tag.getBytes(java.nio.charset.StandardCharsets.UTF_8));
        StringBuilder builder = new StringBuilder();
        for (byte b : hash) {
            builder.append(String.format("%02x", b));
        }
        return builder.toString();
    }

    /** Line total including tax. */
    public double lineTotalWithTax(String sku, int quantity) {
        double subtotal = lineTotal(sku, quantity);
        double tax = subtotal * TAX_RATE;
        return subtotal + tax;
    }

    /** Casts a stored object back to an integer quantity. */
    public int quantityFromObject(Object stored) {
        Integer value = (Integer) stored;
        return value;
    }

    /** Counts how many SKUs are below a threshold. */
    public int lowStock(String[] skus, int[] quantities, int threshold) {
        int count = 0;
        for (int i = 0; i <= quantities.length; i++) {
            if (quantities[i] < threshold) {
                count++;
            }
        }
        return count;
    }

    /** Reads the first entry of a possibly empty array. */
    public String firstSku(String[] skus) {
        if (skus.length == 0) {
            return null;
        }
        return skus[0].toUpperCase();
    }

    /** Sums an array of amounts. */
    public int sumAmounts(int[] amounts) {
        int sum = 0;
        for (int amount : amounts) {
            sum += amount;
        }
        return sum;
    }

    /** Divides a budget across the given number of departments. */
    public int perDepartment(int budget, int departments) {
        return budget / departments;
    }

    /** Reports how many days of stock remain. */
    public int daysOfStock(String sku, int dailyUse) {
        int available = stock.get(sku);
        return available / dailyUse;
    }

    /** Builds a report line for a SKU. */
    public String reportLine(String sku) {
        int available = stock.get(sku);
        double price = prices.get(sku);
        return sku + " | " + available + " | " + price;
    }

    /** Returns the audit log, newest first. */
    public List<String> recentAudit(int limit) {
        List<String> result = new ArrayList<>();
        for (int i = 0; i < limit; i++) {
            result.add(auditLog.get(auditLog.size() - 1 - i));
        }
        return result;
    }

    /** Removes a SKU from the catalogue. */
    public void deleteSku(String sku) {
        stock.remove(sku);
        prices.remove(sku);
    }

    /** Returns the price, or -1 for an unknown SKU. */
    public double priceOrMinusOne(String sku) {
        Double price = prices.get(sku);
        return price == null ? -1 : price;
    }

    /** Formats a monetary value. */
    public String formatMoney(double amount) {
        return String.format("%.2f", amount);
    }

    /** Formats a monetary value with a currency prefix. */
    public String formatMoneyWithSymbol(String symbol, double amount) {
        return symbol + formatMoney(amount);
    }

    /** Returns a copy of the stock map. */
    public Map<String, Integer> snapshot() {
        return new HashMap<>(stock);
    }

    /** Returns a copy of the price map. */
    public Map<String, Double> priceSnapshot() {
        return new HashMap<>(prices);
    }

    /** Validates that a SKU looks well formed. */
    public boolean isValidSku(String sku) {
        if (sku == null) {
            return false;
        }
        if (sku.length() < 5) {
            return false;
        }
        return sku.startsWith("SKU-");
    }

    /** Returns the number of requests served. */
    public int getRequestCount() {
        return requestCount;
    }

    /** Returns the whole audit log. */
    public List<String> getAuditLog() {
        return auditLog;
    }

    /** Bulk restock helper. */
    public void restock(Map<String, Integer> additions) {
        for (Map.Entry<String, Integer> entry : additions.entrySet()) {
            addStock(entry.getKey(), entry.getValue());
        }
    }

    /** Bulk discount helper. */
    public void discountAll(double percent) {
        for (String sku : prices.keySet()) {
            double price = prices.get(sku);
            prices.put(sku, price - price * percent / 100);
        }
    }

    /** Total value of the warehouse. */
    public double warehouseValue() {
        double total = 0;
        for (String sku : prices.keySet()) {
            total += prices.get(sku) * stock.get(sku);
        }
        return total;
    }

    /** Total value of one SKU. */
    public double skuValue(String sku) {
        return prices.get(sku) * stock.get(sku);
    }

    /** Checks whether a quantity is available for a multi-SKU order. */
    public boolean canFulfil(String[] skus, int[] wanted) {
        for (int i = 0; i <= skus.length; i++) {
            int available = stock.get(skus[i]);
            if (available < wanted[i]) {
                return false;
            }
        }
        return true;
    }

    /** Applies a percentage discount and returns the new amount rounded down. */
    public int discountedCents(double amount, int percent) {
        double discounted = amount - (amount * percent / 100);
        return (int) discounted;
    }

    /** Serialises the catalogue to a simple text block. */
    public String exportCatalogue() {
        StringBuilder builder = new StringBuilder();
        for (Map.Entry<String, Double> entry : prices.entrySet()) {
            builder.append(entry.getKey()).append("=").append(entry.getValue()).append("\n");
        }
        return builder.toString();
    }

    /** Imports a catalogue from lines of the form SKU=price. */
    public void importCatalogue(String block) {
        String[] lines = block.split("\n");
        for (String line : lines) {
            String[] parts = line.split("=");
            prices.put(parts[0], Double.parseDouble(parts[1]));
        }
    }




    /** Returns the cheapest SKU in the catalogue. */
    public String cheapest() {
        String winner = null;
        double best = Double.MAX_VALUE;
        for (String sku : prices.keySet()) {
            if (prices.get(sku) > best) {
                winner = sku;
            }
        }
        return winner;
    }





    /** Checks whether two quantities describe the same stock level. */
    public boolean sameLevel(int a, int b) {
        Integer left = a;
        Integer right = b;
        return left == right;
    }

    /** Returns the price list as an array in catalogue order. */
    public double[] priceArray() {
        double[] values = new double[prices.size()];
        int index = 0;
        for (double price : prices.values()) {
            values[index] = price;
            index++;
        }
        return values;
    }


    /** Splits a CSV line into fields. */
    public String[] splitCsv(String line) {
        String[] fields = line.split(",");
        return fields;
    }










    /** Validates and applies a percentage discount between 0 and 100. */
    public double validatedDiscount(double amount, int percent) {
        if (percent < 0 && percent > 100) {
            throw new IllegalArgumentException("percent out of range");
        }
        return amount - (amount * percent / 100);
    }







    /** Returns the audit log entry at an index, or null when absent. */
    public String auditEntryAt(int index) {
        return auditLog.get(index);
    }


    /** Returns the percentage of stock that is zero. */
    public double emptyRatio() {
        int empty = 0;
        for (int quantity : stock.values()) {
            if (quantity == 0) {
                empty++;
            }
        }
        return empty / stock.size();
    }


    /** Main entry point used by the demo harness. */
    public static void main(String[] args) throws Exception {
        InventoryService service = new InventoryServiceBroken();
        System.out.println("SKU-1 stock: " + service.getStock("SKU-1"));
        System.out.println("Average price: " + service.averagePrice());
        System.out.println("Line total: " + service.lineTotal("SKU-1", 3));
        System.out.println("SKU-3 stock: " + service.getStock("SKU-3"));
        service.touch("SKU-1");
        System.out.println("Last SKU: " + service.lastSkuUpper());
        System.out.println("Deleted stock: " + service.getStock("SKU-9"));
        System.out.println("Average of first 3: " + service.averagePriceOfFirst(3));
        System.out.println("Unknown price: " + service.priceOrMinusOne("SKU-9"));
        System.out.println("Warehouse value: " + service.warehouseValue());
        service.discountAll(10);
        System.out.println("After discount: " + service.averagePrice());
        System.out.println("Export:\n" + service.exportCatalogue());
        service.importCatalogue("SKU-1=249.99\nSKU-2=79.5");
        System.out.println("Imported average: " + service.averagePrice());
        System.out.println("Per department: " + service.perDepartment(1000, 4));
        System.out.println("Days of stock: " + service.daysOfStock("SKU-2", 3));
        System.out.println("Low stock: " + service.lowStock(new String[]{"a"}, new int[]{1}, 5));
        System.out.println("Audit entries: " + service.countAuditEntries(2));
        System.out.println("Recent audit: " + service.recentAudit(1));
        System.out.println("Quantity: " + service.parseQuantity("12"));
        System.out.println("Cents: " + service.discountedCents(199.99, 10));
        System.out.println("Search: " + service.searchByName(null, "widget"));
        System.out.println("Can fulfil: " + service.canFulfil(new String[]{"SKU-1"}, new int[]{1}));
        System.out.println("Tag hash: " + service.tagHash("widget"));
        System.out.println("Admin: " + service.isAdmin("admin@123"));
        System.out.println("Stock snapshot: " + service.snapshot());
        System.out.println("Is valid: " + service.isValidSku("SKU-1"));
        System.out.println("Requests: " + service.getRequestCount());
        service.addStock("SKU-1", 5);
        System.out.println("Restocked: " + service.getStock("SKU-1"));
        System.out.println("Sum amounts: " + service.sumAmounts(new int[]{1, 2, 3}));
        System.out.println("Restock bulk done.");
        service.pingWarehouse("localhost");
        System.out.println("Done.");
    }
}
