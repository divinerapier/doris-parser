#!/usr/bin/env bash
# Build and run the reference oracle (development tool; requires java + ANTLR jars).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
ANTLR_JAR="${ANTLR_JAR:-$HOME/.m2/repository/org/antlr/antlr4/4.13.2/antlr4-4.13.2-complete.jar}"
ANTLR_RUNTIME_JAR="${ANTLR_RUNTIME_JAR:-$HOME/.m2/repository/org/antlr/antlr4-runtime/4.13.2/antlr4-runtime-4.13.2.jar}"
BUILD="$ROOT/build/oracle"
mkdir -p "$BUILD/gen" "$BUILD/classes"
if [ ! -f "$BUILD/classes/Oracle.class" ] || [ "${FORCE:-0}" = "1" ]; then
  java -jar "$ANTLR_JAR" -Dlanguage=Java -no-listener -visitor -o "$BUILD/gen" \
    "$ROOT/grammar/DorisLexer.g4" "$ROOT/grammar/DorisParser.g4" >/dev/null
  javac -nowarn -cp "$ANTLR_RUNTIME_JAR" -d "$BUILD/classes" \
    "$BUILD/gen"/*.java "$HERE/Oracle.java"
fi
exec java -cp "$ANTLR_RUNTIME_JAR:$BUILD/classes" Oracle "$@"
