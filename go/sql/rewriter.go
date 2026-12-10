package sql

// The staged rewrite builder: one parse, many rewrites, one splice.
//
// RewriteLimit, RewriteSelect and RewriteWhere each parse their input, so
// calling them one after another parses the same SQL three times and re-reads
// the result twice.  The builder parses once, collects every edit against that
// single tree, and applies them in one go:
//
//	output, err := sql.Rewrite(text).
//		Select().Allow("a", "b").
//		Where().Allow("org = 9").
//		Limit(100).Set().
//		SQL()
//
// The stage type enforces the order the SQL grammar enforces: Allow and Deny
// only exist on SelectStage and WhereStage, so they cannot be called before a
// target is chosen.

// RewriteConfig tracks which stages have already emitted edits, so entering the
// same stage twice is an error rather than a silent double rewrite.  It is not
// the parse [Options]; those are fixed when [Rewrite] parses the text.
type RewriteConfig struct {
	hasSelect bool
	hasWhere  bool
	hasLimit  bool
}

// Rewriter is a parsed statement with collected edits; see [Rewrite].
type Rewriter struct {
	text     string
	options  *Options
	root     *Node
	config   RewriteConfig
	edits    []rewriteEdit
	planning error
}

// Rewrite parses text once and starts a staged rewrite.
//
//	output, err := sql.Rewrite("select * from t").
//		Select().Allow("a", "b").
//		Where().Allow("a > 0").
//		Limit(100).Set().
//		SQL()
//
// A nil opts means [DefaultOptions].  Parse errors are reported by SQL, once.
func Rewrite(text string, opts *Options) *Rewriter {
	rewriter := &Rewriter{text: text, options: opts}
	statement, err := singleStatement(text, opts)
	if err != nil {
		rewriter.planning = err
		return rewriter
	}
	rewriter.root = statement.Node
	return rewriter
}

// SQL returns the rewritten SQL, or the first error any stage reported.
func (r *Rewriter) SQL() (string, error) {
	if r.planning != nil {
		return "", r.planning
	}
	return spliceEdits(r.text, r.edits), nil
}

// Select chooses the select list as the next target.
func (r *Rewriter) Select() *SelectStage { return &SelectStage{rewriter: r} }

// Where chooses the WHERE clause as the next target.
func (r *Rewriter) Where() *WhereStage { return &WhereStage{rewriter: r} }

// Limit chooses the LIMIT as the next target; Set and Min pick the mode.
func (r *Rewriter) Limit(value int) *LimitStage {
	return &LimitStage{rewriter: r, value: value}
}

// SelectStage is the select list of a statement.
type SelectStage struct{ rewriter *Rewriter }

// Allow keeps only the select items whose alias or columns are all in names.
func (s *SelectStage) Allow(names ...string) *Rewriter {
	return s.rewriter.planSelect(names, nil)
}

// Deny drops the select items touching a denied column.
func (s *SelectStage) Deny(names ...string) *Rewriter {
	return s.rewriter.planSelect(nil, names)
}

// SQL returns the rewritten SQL, or the first error any stage reported.
func (s *SelectStage) SQL() (string, error) { return s.rewriter.SQL() }

// WhereStage is the WHERE clause of a statement.  Allow and Deny may be
// combined, exactly as in [RewriteWhere].
type WhereStage struct{ rewriter *Rewriter }

// Allow OR-s the conditions together and AND-s them into the existing WHERE.
func (w *WhereStage) Allow(conditions ...string) *Rewriter {
	return w.rewriter.planWhere(conditions, nil)
}

// Deny AND-s the negated conditions into the existing WHERE.
func (w *WhereStage) Deny(conditions ...string) *Rewriter {
	return w.rewriter.planWhere(nil, conditions)
}

// SQL returns the rewritten SQL, or the first error any stage reported.
func (w *WhereStage) SQL() (string, error) { return w.rewriter.SQL() }

// LimitStage is the LIMIT of a statement; Set and Min choose the mode.
type LimitStage struct {
	rewriter *Rewriter
	value    int
}

// Set replaces the limit with value (and offset when given).
func (l *LimitStage) Set(offset *int) *Rewriter {
	return l.rewriter.planLimit(l.value, offset, "set")
}

// Min keeps the smaller of the existing limit and value.
func (l *LimitStage) Min() *Rewriter { return l.rewriter.planLimit(l.value, nil, "min") }

// SQL returns the rewritten SQL, or the first error any stage reported.
func (l *LimitStage) SQL() (string, error) { return l.rewriter.SQL() }

// planSelect records the select-list edits.
func (r *Rewriter) planSelect(allow, deny []string) *Rewriter {
	if r.planning != nil {
		return r
	}
	if r.config.hasSelect {
		r.planning = rewriteError("the select list has already been configured")
		return r
	}
	r.config.hasSelect = true
	edits, err := planSelect(r.text, r.root, allow, deny, false)
	if err != nil {
		r.planning = err
		return r
	}
	r.edits = append(r.edits, edits...)
	return r
}

// planWhere records the WHERE edits.
func (r *Rewriter) planWhere(allow, deny []string) *Rewriter {
	if r.planning != nil {
		return r
	}
	if r.config.hasWhere {
		r.planning = rewriteError("the where condition has already been configured")
		return r
	}
	r.config.hasWhere = true
	edits, err := planWhere(r.text, r.options, r.root, allow, deny, false)
	if err != nil {
		r.planning = err
		return r
	}
	r.edits = append(r.edits, edits...)
	return r
}

// planLimit records the LIMIT edits.
func (r *Rewriter) planLimit(value int, offset *int, mode string) *Rewriter {
	if r.planning != nil {
		return r
	}
	if r.config.hasLimit {
		r.planning = rewriteError("the limit has already been configured")
		return r
	}
	r.config.hasLimit = true
	edits, err := planLimit(r.text, r.options, r.root, value, offset, mode, false)
	if err != nil {
		r.planning = err
		return r
	}
	r.edits = append(r.edits, edits...)
	return r
}
