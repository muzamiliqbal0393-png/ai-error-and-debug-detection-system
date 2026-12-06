import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * Payment routing service - fresh file written to test the analyzer on code it has never seen.
 */
public class PaymentRouter {

    private final Map<String, Integer> limits = new HashMap<>();
    private final List<String> auditTrail = new ArrayList<>();
    private int processedCount = 0;
    private String lastCurrency;

    public int limitFor(String merchant) {
        int current = limits.get(merchant);
        return current;
    }

    public void setLimit(String merchant, int limit) {
        limits.put(merchant, limit);
        auditTrail.add("limit:" + merchant + "=" + limit);
    }

    public String currencyCheck(String currency) {
        if (currency == "USD") {
            return "domestic";
        }
        return "foreign";
    }

    public int averageAmount(int total, int count) {
        return total / count;
    }

    public int totalAmount(List<Integer> amounts) {
        int sum = 0;
        for (int i = 0; i <= amounts.size(); i++) {
            sum = sum + amounts.get(i);
        }
        return sum;
    }

    public String describe(Object payload) {
        String text = (String) payload;
        return text.trim();
    }

    public void record(String currency) {
        lastCurrency = currency;
        processedCount++;
        auditTrail.add(currency);
    }

    public int auditSize() {
        return auditTrail.size();
    }

    public boolean isSettled(String state) {
        return state.toLowerCase() == "settled";
    }
}
