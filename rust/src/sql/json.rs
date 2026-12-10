//! Minimal JSON value used by the `to_dict` / `to_json` helpers.
//!
//! The crate is dependency free, so the high-level layer ships the small value
//! type it needs instead of pulling in a serialization crate.  Rendering follows
//! Python's `json.dumps`: `", "` between array items and object members,
//! `": "` after object keys, no ASCII escaping (UTF-8 is emitted verbatim).

use std::fmt;

/// Render an optional string as a JSON string, or `null` when absent.
///
/// This is the shape the `to_dict()` helpers use for every optional field.
pub(crate) fn optional_text(value: &Option<String>) -> Json {
    match value {
        Some(text) => Json::String(text.clone()),
        None => Json::Null,
    }
}

/// A JSON value.
///
/// It plays the role of the Python `dict` / `list` / scalar values returned by
/// `to_dict()` in the reference implementation.
#[derive(Debug, Clone, PartialEq)]
pub enum Json {
    /// `null`
    Null,
    /// `true` / `false`
    Bool(bool),
    /// An integer number.
    Number(i128),
    /// A string.
    String(String),
    /// An array.
    Array(Vec<Json>),
    /// An object; member order is preserved.
    Object(Vec<(String, Json)>),
}

impl Json {
    /// Look up an object member by key.
    pub fn get(&self, key: &str) -> Option<&Json> {
        match self {
            Json::Object(members) => members
                .iter()
                .find(|(name, _)| name == key)
                .map(|(_, value)| value),
            _ => None,
        }
    }

    /// The value as a string, when it is one.
    pub fn as_str(&self) -> Option<&str> {
        match self {
            Json::String(text) => Some(text),
            _ => None,
        }
    }

    /// The value as a boolean, when it is one.
    pub fn as_bool(&self) -> Option<bool> {
        match self {
            Json::Bool(flag) => Some(*flag),
            _ => None,
        }
    }

    /// The value as an integer, when it is one.
    pub fn as_i128(&self) -> Option<i128> {
        match self {
            Json::Number(number) => Some(*number),
            _ => None,
        }
    }

    /// The value as an array slice, when it is one.
    pub fn as_array(&self) -> Option<&[Json]> {
        match self {
            Json::Array(items) => Some(items),
            _ => None,
        }
    }

    /// The value as object members, when it is one.
    pub fn as_object(&self) -> Option<&[(String, Json)]> {
        match self {
            Json::Object(members) => Some(members),
            _ => None,
        }
    }

    /// Render the compact form (`json.dumps(value)` in Python).
    pub fn to_json(&self) -> String {
        let mut out = String::new();
        self.render(&mut out, None, 0);
        out
    }

    /// Render with `indent` spaces per nesting level
    /// (`json.dumps(value, indent=indent)` in Python).
    pub fn to_json_pretty(&self, indent: usize) -> String {
        let mut out = String::new();
        self.render(&mut out, Some(indent), 0);
        out
    }

    fn render(&self, out: &mut String, indent: Option<usize>, level: usize) {
        match self {
            Json::Null => out.push_str("null"),
            Json::Bool(true) => out.push_str("true"),
            Json::Bool(false) => out.push_str("false"),
            Json::Number(number) => out.push_str(&number.to_string()),
            Json::String(text) => write_json_string(out, text),
            Json::Array(items) => {
                if items.is_empty() {
                    out.push_str("[]");
                    return;
                }
                out.push('[');
                for (index, item) in items.iter().enumerate() {
                    begin_item(out, indent, level, index);
                    item.render(out, indent, level + 1);
                }
                end_container(out, indent, level, ']');
            }
            Json::Object(members) => {
                if members.is_empty() {
                    out.push_str("{}");
                    return;
                }
                out.push('{');
                for (index, (key, value)) in members.iter().enumerate() {
                    begin_item(out, indent, level, index);
                    write_json_string(out, key);
                    out.push_str(": ");
                    value.render(out, indent, level + 1);
                }
                end_container(out, indent, level, '}');
            }
        }
    }
}

impl fmt::Display for Json {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.to_json())
    }
}

/// Separate items: `","` plus a newline + indentation (pretty) or a space
/// (compact).  The first item only gets the newline + indentation.
fn begin_item(out: &mut String, indent: Option<usize>, level: usize, index: usize) {
    if index > 0 {
        out.push(',');
    }
    match indent {
        Some(step) => newline(out, step, level + 1),
        None => {
            if index > 0 {
                out.push(' ');
            }
        }
    }
}

fn end_container(out: &mut String, indent: Option<usize>, level: usize, bracket: char) {
    if let Some(step) = indent {
        newline(out, step, level);
    }
    out.push(bracket);
}

fn newline(out: &mut String, step: usize, level: usize) {
    out.push('\n');
    for _ in 0..step.saturating_mul(level) {
        out.push(' ');
    }
}

/// Escape `text` the way `json.dumps(..., ensure_ascii=False)` does.
fn write_json_string(out: &mut String, text: &str) {
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            ch if (ch as u32) < 0x20 => {
                let value = ch as u32;
                out.push_str("\\u00");
                out.push(hex_digit(value >> 4));
                out.push(hex_digit(value & 0xF));
            }
            ch => out.push(ch),
        }
    }
    out.push('"');
}

fn hex_digit(value: u32) -> char {
    match value & 0xF {
        digit @ 0..=9 => char::from(b'0' + digit as u8),
        digit => char::from(b'a' + (digit - 10) as u8),
    }
}
