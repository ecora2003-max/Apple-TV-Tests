#!/usr/bin/env bash
set -euo pipefail
umask 077
[[ $# == 1 ]]
src=$(cd "$(dirname "$0")" && pwd)
tools=${ANDROID_BUILD_TOOLS:-${ANDROID_HOME:?}/build-tools/35.0.0}
platform=${ANDROID_JAR:-${ANDROID_HOME:?}/platforms/android-34/android.jar}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/classes" "$work/dex"
if command -v javac >/dev/null; then
  javac -source 8 -target 8 -Xlint:-options -classpath "$platform" -d "$work/classes" "$src/FocusProbe.java"
else
  java -jar "${ECJ_JAR:?}" -8 -proc:none -classpath "$platform" -d "$work/classes" "$src/FocusProbe.java"
fi
python3 -m zipfile -c "$work/classes.jar" "$work/classes/tv"
"$tools/d8" --min-api 30 --lib "$platform" --output "$work/dex" "$work/classes.jar"
"$tools/aapt" package -f -M "$src/AndroidManifest.xml" -I "$platform" -F "$work/helper.apk"
python3 - "$work" <<'PY'
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
import sys
d = Path(sys.argv[1])
with ZipFile(d/'helper.apk', 'a', ZIP_DEFLATED) as apk:
    apk.write(d/'dex/classes.dex', 'classes.dex')
PY
"$tools/zipalign" -f 4 "$work/helper.apk" "$work/aligned.apk"
keytool -genkeypair -keystore "$work/test.p12" -storetype PKCS12 -alias ephemeral -storepass throwaway \
  -keypass throwaway -dname "CN=Disposable focus test" -keyalg RSA -keysize 2048 -validity 2 >/dev/null 2>&1
"$tools/apksigner" sign --ks "$work/test.p12" --ks-pass pass:throwaway --out "$1" "$work/aligned.apk"
"$tools/apksigner" verify "$1"
