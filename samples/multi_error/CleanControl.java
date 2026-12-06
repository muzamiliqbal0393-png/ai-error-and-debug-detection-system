// Negative control for Java: guarded, validated code with no planted defects.
import java.util.HashMap;
import java.util.List;
import java.util.Map;

public class CleanControl {

    private final Map<String, Integer> stock = new HashMap<>();

    public CleanControl() {
        stock.put("SKU-1", 12);
        stock.put("SKU-2", 0);
    }

    public int stockOf(String sku) {
        return stock.getOrDefault(sku, 0);
    }

    public boolean removeStock(String sku, int quantity) {
        int available = stock.getOrDefault(sku, 0);
        if (quantity <= 0 || available < quantity) {
            return false;
        }
        stock.put(sku, available - quantity);
        return true;
    }

    public double averageQuantity() {
        if (stock.isEmpty()) {
            return 0.0;
        }
        int total = 0;
        for (int quantity : stock.values()) {
            total += quantity;
        }
        return (double) total / stock.size();
    }

    public int perDepartment(int budget, int departments) {
        if (departments == 0) {
            return 0;
        }
        return budget / departments;
    }

    public int quantityAt(int[] values, int index) {
        if (index < 0 || index >= values.length) {
            return 0;
        }
        return values[index];
    }

    public String describe(int quantity) {
        if (quantity <= 0) {
            return "out of stock";
        }
        if (quantity < 5) {
            return "low";
        }
        return "normal";
    }

    public boolean isDefaultSku(String sku) {
        return "SKU-".equals(sku);
    }

    public boolean isMissing(String sku) {
        return sku == null;
    }

    public char firstChar(String text) {
        if (text == null || text.isEmpty()) {
            return '\0';
        }
        return text.charAt(0);
    }

    public int parseQuantity(String raw) {
        if (raw == null) {
            return 0;
        }
        try {
            return Integer.parseInt(raw);
        } catch (NumberFormatException ignored) {
            return 0;
        }
    }

    public int total(List<Integer> values) {
        int total = 0;
        for (int value : values) {
            total += value;
        }
        return total;
    }

    public static void main(String[] args) {
        CleanControl control = new CleanControl();
        System.out.println(control.stockOf("SKU-1"));
        System.out.println(control.averageQuantity());
        System.out.println(control.perDepartment(100, 4));
        System.out.println(control.quantityAt(new int[]{1, 2}, 1));
        System.out.println(control.describe(0));
        System.out.println(control.isDefaultSku("SKU-"));
        System.out.println(control.parseQuantity("12"));
        System.out.println(control.total(List.of(1, 2, 3)));
    }
}
