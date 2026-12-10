package dorisparser

// This file declares the table types referenced by the generated parse tables
// in tables_gen.go.  The layout is specified by docs/ir-format.md and shared
// with the Rust port; tables_gen.go itself is generated and must not be edited.

// automaton is a deterministic finite automaton over code points, stored in
// compressed sparse row form: the edges of state s are the indexes
// [edgeOff[s], edgeOff[s+1]) and edge i covers the inclusive range
// [edgeLo[i], edgeHi[i]] with target edgeTo[i].  The ranges of a state are
// sorted and disjoint, so a transition is a binary search.
type automaton struct {
	accept  []int32 // per state: accepted token kind, or 0
	edgeOff []int32 // CSR offsets, len(edgeOff) == len(accept)+1
	edgeLo  []int32 // inclusive code point range start
	edgeHi  []int32 // inclusive code point range end
	edgeTo  []int32 // target state
}

// tokenCommand is the lexer command attached to a token rule.
//
// kind is 0 none, 1 skip, 2 channel, 3 type, 4 more.  For channel and type,
// value is the channel number or the replacement token kind.
type tokenCommand struct {
	kind  int32
	value int32
}

// specialRule is a token rule matched by a hand written scanner rather than by
// the DFA; matcher names the scanner ("nested_block_comment").
type specialRule struct {
	name    string
	kind    int32
	matcher string
	command tokenCommand
}

// altEntry describes one parser alternative.
//
// label indexes parserAltLabels (0 means the alternative is unlabelled), pc is
// the program counter of its first instruction, prec is its precedence for
// left-recursive rules, firstSet indexes parserSets and nullable reports
// whether the alternative can match the empty string.
type altEntry struct {
	label    int32
	pc       int32
	prec     int32
	firstSet int32
	nullable bool
}

// ruleMeta holds the alternatives of one parser rule.  Left-recursive rules
// (lr true) carry primaries and suffixes instead of alts, plus the element
// label bound to the left operand of each suffix.
type ruleMeta struct {
	lr              bool
	primaries       []altEntry
	suffixes        []altEntry
	suffixHeadLabel []int32
	alts            []altEntry
}

// choiceEntry is one branch of a FIRST-dispatched CHOICE table.
type choiceEntry struct {
	pc       int32
	set      int32
	nullable bool
}

// choiceTable is the dispatch table of one CHOICE opcode.
type choiceTable struct {
	entries []choiceEntry
}
