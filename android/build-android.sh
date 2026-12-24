#!/usr/bin/env bash
# Build the X邮箱 Android APK.
# Toolchain lives in ~/workspace/android-build (JDK 17, Android SDK 35,
# Gradle 8.13, local Maven repo populated via Python because Java
# network access is blocked on this VM; Gradle runs against it).
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
BUILD_DIR="${ANDROID_BUILD_DIR:-$HOME/workspace/android-build}"
APP_SRC="${X_MAILBOX_PC_SRC:-$PROJECT_DIR/../windows/mail_manager}"
PY_DIR="$PROJECT_DIR/app/src/main/python"

# Guard: the version the app reports (android_main.py XIAOPINGGUO_VERSION,
# shown in settings and used by update check) must equal build.gradle
# versionName. 1.6.27 shipped reporting 1.6.26, so it looked like the
# upgrade never happened and update check looped.
ANDROID_VERSION="$(sed -nE 's/.*versionName "([0-9]+\.[0-9]+\.[0-9]+)".*/\1/p' "$PROJECT_DIR/app/build.gradle" | head -n 1)"
REPORTED_VERSION="$(sed -nE 's/.*"XIAOPINGGUO_VERSION": "([0-9]+\.[0-9]+\.[0-9]+)".*/\1/p' "$PY_DIR/android_main.py" | head -n 1)"
if [ -z "$ANDROID_VERSION" ] || [ "$ANDROID_VERSION" != "$REPORTED_VERSION" ]; then
  echo "版本不一致: build.gradle versionName=$ANDROID_VERSION android_main.py XIAOPINGGUO_VERSION=$REPORTED_VERSION" >&2
  exit 1
fi

# Sync the current backend/frontend into the app (clean, no caches/data).
if [ "$APP_SRC" != "$PY_DIR/mail_manager" ]; then
  rm -rf "$PY_DIR/mail_manager"
  mkdir -p "$PY_DIR/mail_manager"
  cp -R "$APP_SRC"/. "$PY_DIR/mail_manager/"
fi
find "$PY_DIR/mail_manager" -name '__pycache__' -type d -prune -exec rm -rf {} +
find "$PY_DIR/mail_manager" -name '*.pyc' -delete
# Android version marker in the UI.
PC_VERSION="$(sed -nE 's/.*"XIAOPINGGUO_VERSION": "([0-9]{4}-[0-9]{2}-[0-9]{2}[a-z])".*/\1/p' "$(dirname "$APP_SRC")/launcher.py" 2>/dev/null | head -n 1)"
sed -i -E "s/版本 [0-9]{4}-[0-9]{2}-[0-9]{2}[a-z]/安卓版 $ANDROID_VERSION（${PC_VERSION:-2026-12-23g}）/" \
  "$PY_DIR/mail_manager/static/index.html"

export JAVA_HOME="$BUILD_DIR/jdk"
export ANDROID_HOME="$BUILD_DIR/sdk"
export GRADLE_USER_HOME="$BUILD_DIR/gradle-home"
export PATH="$JAVA_HOME/bin:$PATH"
export LOCAL_MAVEN_REPO="file://$BUILD_DIR/local-maven"
export KEYSTORE_PATH="$BUILD_DIR/xmailbox-release.keystore"
export KEYSTORE_PASSWORD="$(cat "$BUILD_DIR/keystore-password.txt")"
echo "sdk.dir=$ANDROID_HOME" > "$PROJECT_DIR/local.properties"

cd "$PROJECT_DIR"
if [ $# -gt 0 ]; then
  TASKS=("$@")
else
  TASKS=(
    :app:generateReleasePythonRequirementsAssets
    :app:generateReleasePythonSourceAssets
    :app:generateReleasePythonBuildAssets
    :app:mergeReleaseJniLibFolders
    :app:processReleaseResources
    :app:dumpRuntimeClasspath
  )
fi
# Invoke Gradle in-process: the daemon's localhost socket is blocked
# on this VM, and matching JVM opts avoids forking a single-use daemon.
export LANG=C.UTF-8 LC_ALL=C.UTF-8
"$JAVA_HOME/bin/java" -Xmx1536m -XX:MaxMetaspaceSize=512m \
  -Dfile.encoding=UTF-8 \
  -javaagent:"$BUILD_DIR/gradle-8.13/lib/agents/gradle-instrumentation-agent-8.13.jar" \
  -cp "$BUILD_DIR/gradle-8.13/lib/gradle-launcher-8.13.jar" \
  org.gradle.launcher.GradleMain --no-daemon "${TASKS[@]}"

if [ $# -eq 0 ]; then
  # Worker-daemon sockets are blocked on this VM: assemble/sign directly.
  python3 "$PROJECT_DIR/assemble_apk.py"
  APK="$PROJECT_DIR/app/build/outputs/apk/release/app-release.apk"
  [ -f "$APK" ] || APK="$PROJECT_DIR/app/build/outputs/apk/release/app-release-unsigned.apk"
  echo "APK: $APK"
  ls -lh "$APK"
fi
