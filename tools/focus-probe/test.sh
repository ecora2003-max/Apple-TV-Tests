#!/usr/bin/env bash
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
sdk=${ANDROID_JAR:-${ANDROID_HOME:?}/platforms/android-34/android.jar}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/production" "$tmp/test"
if command -v javac >/dev/null; then
  compiler=(javac -source 8 -target 8 -Xlint:-options)
else
  compiler=(java -jar "${ECJ_JAR:?}" -8 -proc:none -nowarn)
fi
"${compiler[@]}" -classpath "$sdk" -d "$tmp/production" "$src/FocusProbe.java"
mapfile -t tests < <(find "$src/test" -name '*.java' | sort)
"${compiler[@]}" -classpath "$sdk" -d "$tmp/test" "${tests[@]}"
java -classpath "$tmp/test:$tmp/production:$sdk" ResolverChecks
