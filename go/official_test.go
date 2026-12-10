package dorisparser

import (
	"bufio"
	"os"
	"strings"
	"testing"
)

// readOfficialLines loads one of the shared official-corpus files.
func readOfficialLines(t *testing.T, name string) []string {
	t.Helper()
	f, err := os.Open("../testdata/official/" + name)
	if err != nil {
		t.Fatalf("open %s: %v", name, err)
	}
	defer f.Close()
	var lines []string
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 0, 1<<20), 1<<26)
	for sc.Scan() {
		line := sc.Text()
		if strings.TrimSpace(line) == "" {
			continue
		}
		lines = append(lines, line)
	}
	if err := sc.Err(); err != nil {
		t.Fatalf("scan %s: %v", name, err)
	}
	return lines
}

// unescapeOfficial decodes the shared one-line escaping (\\\\, \\n, \\r, \\t).
func unescapeOfficial(s string) string {
	if !strings.ContainsRune(s, '\\') {
		return s
	}
	var b strings.Builder
	b.Grow(len(s))
	for i := 0; i < len(s); i++ {
		c := s[i]
		if c != '\\' || i+1 >= len(s) {
			b.WriteByte(c)
			continue
		}
		i++
		switch s[i] {
		case 'n':
			b.WriteByte('\n')
		case 't':
			b.WriteByte('\t')
		case 'r':
			b.WriteByte('\r')
		default:
			b.WriteByte(s[i])
		}
	}
	return b.String()
}

// TestOfficialFECorpus runs the SQL extracted from the Apache Doris FE parser
// unit tests (fe/fe-core/src/test/java/org/apache/doris/nereids/**) and checks
// that every statement matches the ANTLR reference verdict and tree.
func TestOfficialFECorpus(t *testing.T) {
	cases := readOfficialLines(t, "fe-cases.txt")
	expected := readOfficialLines(t, "fe-expected.txt")
	if len(cases) != len(expected) {
		t.Fatalf("corpus is not aligned: %d cases, %d expectations", len(cases), len(expected))
	}
	if len(cases) < 2000 {
		t.Fatalf("official corpus looks truncated: %d cases", len(cases))
	}
	failures := 0
	for i, raw := range cases {
		sql := unescapeOfficial(raw)
		tree, err := Parse(sql)
		got := "FAIL"
		if err == nil {
			got = "OK\t" + tree.SexprRuleNames()
		}
		if got != expected[i] {
			failures++
			if failures <= 10 {
				t.Errorf("official case %d failed:\n  sql      %q\n  expected %s\n  got      %s",
					i, sql, truncateOfficial(expected[i], 140), truncateOfficial(got, 140))
			}
		}
	}
	t.Logf("official fe corpus: %d/%d passed", len(cases)-failures, len(cases))
	if failures > 0 {
		t.Fatalf("%d/%d official cases failed", failures, len(cases))
	}
}

func truncateOfficial(s string, n int) string {
	if len(s) <= n {
		return s
	}
	return s[:n] + "..."
}
