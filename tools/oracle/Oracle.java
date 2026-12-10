import java.io.*;
import java.util.*;
import org.antlr.v4.runtime.*;
import org.antlr.v4.runtime.tree.*;
import org.antlr.v4.runtime.misc.Interval;

/**
 * Reference oracle: parses Doris SQL with the ANTLR generated parser from the
 * vendored grammar.  Development tool only; not part of the libraries.
 *
 * Usage: java Oracle <statements-file> <accept|tree|tokens> [nobackslash]
 * The statements file has one statement per line with "\n" escaped.
 */
public class Oracle {
    static class Upper implements CharStream {
        final CharStream in;
        Upper(CharStream i) { in = i; }
        public String getText(Interval i) { return in.getText(i); }
        public void consume() { in.consume(); }
        public int LA(int i) {
            int c = in.LA(i);
            if (c == 0 || c == IntStream.EOF) return c;
            if (c >= 'a' && c <= 'z') return c - 32;
            return Character.toUpperCase(c);
        }
        public String getSourceName() { return in.getSourceName(); }
        public int index() { return in.index(); }
        public int mark() { return in.mark(); }
        public void release(int m) { in.release(m); }
        public void seek(int i) { in.seek(i); }
        public int size() { return in.size(); }
    }

    static String tree(ParseTree t, DorisParser p, ParserRuleContext parent) {
        if (t instanceof TerminalNode) {
            Token tok = ((TerminalNode) t).getSymbol();
            String name = DorisParser.VOCABULARY.getSymbolicName(tok.getType());
            return name == null ? tok.getText() : name;
        }
        ParserRuleContext ctx = (ParserRuleContext) t;
        String rule = DorisParser.ruleNames[ctx.getRuleIndex()];
        StringBuilder sb = new StringBuilder("(").append(rule);
        for (int i = 0; i < t.getChildCount(); i++) {
            sb.append(' ').append(tree(t.getChild(i), p, ctx));
        }
        return sb.append(')').toString();
    }

    static String unescape(String s) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '\\' && i + 1 < s.length()) {
                char n = s.charAt(++i);
                switch (n) {
                    case 'n': sb.append('\n'); break;
                    case 't': sb.append('\t'); break;
                    case 'r': sb.append('\r'); break;
                    case '\\': sb.append('\\'); break;
                    default: sb.append(n);
                }
            } else {
                sb.append(c);
            }
        }
        return sb.toString();
    }

    public static void main(String[] args) throws Exception {
        String file = args[0];
        String mode = args.length > 1 ? args[1] : "accept";
        boolean noBackslash = args.length > 2 && args[2].equals("nobackslash");
        List<String> lines = new ArrayList<>();
        try (BufferedReader br = new BufferedReader(new InputStreamReader(new FileInputStream(file), "UTF-8"))) {
            String line;
            while ((line = br.readLine()) != null) lines.add(line);
        }
        PrintStream out = new PrintStream(new FileOutputStream(FileDescriptor.out), true, "UTF-8");
        for (String raw : lines) {
            String sql = unescape(raw);
            DorisLexer lexer = new DorisLexer(new Upper(CharStreams.fromString(sql)));
            lexer.isNoBackslashEscapes = noBackslash;
            if ("tokens".equals(mode)) {
                CommonTokenStream ts = new CommonTokenStream(lexer);
                ts.fill();
                StringBuilder sb = new StringBuilder();
                for (Token t : ts.getTokens()) {
                    if (t.getType() == Token.EOF) continue;
                    String name = DorisLexer.VOCABULARY.getSymbolicName(t.getType());
                    if (sb.length() > 0) sb.append(',');
                    sb.append(name == null ? t.getText() : name).append(':').append(t.getChannel());
                }
                out.println("OK\t" + sb);
                continue;
            }
            CommonTokenStream ts = new CommonTokenStream(lexer);
            DorisParser parser = new DorisParser(ts);
            parser.removeErrorListeners();
            final List<String> errors = new ArrayList<>();
            parser.addErrorListener(new BaseErrorListener() {
                @Override public void syntaxError(Recognizer<?, ?> r, Object o, int line, int pos, String msg, RecognitionException e) {
                    errors.add(line + ":" + pos + " " + msg);
                }
            });
            ParseTree t = parser.multiStatements();
            if (!errors.isEmpty()) {
                out.println("FAIL\t" + errors.get(0));
            } else if ("tree".equals(mode)) {
                out.println("OK\t" + tree(t, parser, null));
            } else {
                out.println("OK");
            }
        }
    }
}
