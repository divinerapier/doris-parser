//! Code point helpers shared by the text-level operations.
//!
//! Every offset used by the low-level runtime is a **code point** offset, so
//! the text-level helpers of this module work on a `Vec<char>` view of the
//! source instead of byte offsets.

/// The source text split into code points.
pub(crate) fn chars(text: &str) -> Vec<char> {
    text.chars().collect()
}

/// The code point slice `[start, end)` of `chars`, clamped to its length.
pub(crate) fn slice(chars: &[char], start: usize, end: usize) -> String {
    let end = end.min(chars.len());
    let start = start.min(end);
    chars[start..end].iter().collect()
}

/// Strip whitespace and one layer of matching backtick/double/single quotes.
pub(crate) fn unquote(text: &str) -> String {
    let text = text.trim();
    let mut chars = text.chars();
    let (Some(first), Some(last)) = (chars.next(), chars.next_back()) else {
        return text.to_string();
    };
    if first == last && matches!(first, '`' | '"' | '\'') {
        return chars.as_str().to_string();
    }
    text.to_string()
}
