def test_probe():
    from app.analyzers.java_analyzer import JavaAnalyzer
    result = JavaAnalyzer().analyze("public class Demo {\n    public static void main(String[] a) {\n        System.out.println(x)\n    }\n}")
    for tool in result.tools:
        if tool["name"] == "javac":
            print("\nPROBE TOOL:", {k: v for k, v in tool.items() if k in ("status", "message", "returncode")})
