#!/bin/sh
# Explicitly isolated comparison tool. No signing, installation or device calls.
set -eu
umask 077
[ "$#" = 2 ] && [ "$1" = --software-local-test-v2 ] || exit 2
: "${WB_INVENTORY_SDK:?}" "${JAVA_HOME:?}"
case "$2" in /*) ;; *) exit 2;; esac
out=$2
src=$(cd "$(dirname "$0")/../adapters/local_test" && pwd -P)
sdk=$WB_INVENTORY_SDK
api=$sdk/platforms/android-34/android.jar
mkdir "$out"
mkdir "$out/classes" "$out/dex"
/usr/bin/clang -arch arm64 -Wall -Wextra -Werror -O0 -framework CoreFoundation -framework Security \
  "$src/approval_v2.c" -o "$out/approval-review"
/usr/bin/otool -L "$out/approval-review"
"$JAVA_HOME/bin/javac" -proc:none --release 11 -cp "$api" -d "$out/classes" "$src/BootReviewV2.java"
"$sdk/build-tools/34.0.0/d8" --min-api 29 --lib "$api" --output "$out/dex" \
  "$out/classes/workbench/runner/BootReviewV2.class"
(cd "$out" && /usr/bin/shasum -a 256 approval-review dex/classes.dex)
