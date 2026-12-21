#!/usr/bin/env python3
"""Assemble + sign the APK manually.

Gradle worker-daemon sockets are blocked on the build VM, so Gradle
only runs the resource/Python-asset tasks; javac, d8, zipalign and
apksigner are invoked directly here (all local, no sockets).
"""
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

PROJECT = Path(__file__).parent
BUILD = Path(os.environ.get("ANDROID_BUILD_DIR", Path.home() / "workspace/android-build"))
APP_BUILD = PROJECT / "app/build"
SDK = BUILD / "sdk"
BT = SDK / "build-tools/35.0.0"
JAVA = BUILD / "jdk/bin/java"
JAVAC = BUILD / "jdk/bin/javac"
ANDROID_JAR = SDK / "platforms/android-35/android.jar"
CHAQUOPY_JAVA = (
    BUILD
    / "local-maven/com/chaquo/python/runtime/chaquopy_java/17.0.0/chaquopy_java-17.0.0.jar"
)
R_JAR = (
    APP_BUILD
    / "intermediates/compile_and_runtime_not_namespaced_r_class_jar/release"
    / "processReleaseResources/R.jar"
)
AP_FILE = (
    APP_BUILD
    / "intermediates/linked_resources_binary_format/release"
    / "processReleaseResources/linked-resources-binary-format-release.ap_"
)
JNI_DIR = (
    APP_BUILD
    / "intermediates/merged_jni_libs/release/mergeReleaseJniLibFolders/out"
)
OUT_DIR = APP_BUILD / "outputs/apk/release"
WORK = APP_BUILD / "manual-apk"


def run(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    classes = WORK / "classes"
    dex = WORK / "dex"
    classes.mkdir(parents=True)
    dex.mkdir(parents=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Compile Java (MainActivity + R classes from R.jar).
    sources = list((PROJECT / "app/src/main/java").rglob("*.java"))
    run([
        JAVAC, "-source", "17", "-target", "17", "-encoding", "UTF-8",
        "-cp", f"{ANDROID_JAR}:{CHAQUOPY_JAVA}:{R_JAR}",
        "-d", classes, *sources,
    ])
    with zipfile.ZipFile(R_JAR) as z:
        z.extractall(classes)

    # Dex (includes Chaquopy Java runtime classes).
    run([
        JAVA, "-cp", BT / "lib/d8.jar", "com.android.tools.r8.D8",
        "--release", "--min-api", "24", "--lib", ANDROID_JAR,
        "--output", dex, *sorted(classes.rglob("*.class")), CHAQUOPY_JAVA,
    ])

    # Zip the APK: linked resources + dex + chaquopy assets + jni libs.
    unsigned = WORK / "app-unsigned.apk"
    with zipfile.ZipFile(unsigned, "w") as apk:
        with zipfile.ZipFile(AP_FILE) as ap:
            for name in ap.namelist():
                if name.endswith("/"):
                    continue
                compress = (
                    zipfile.ZIP_STORED
                    if name == "resources.arsc"
                    else zipfile.ZIP_DEFLATED
                )
                apk.writestr(name, ap.read(name), compress_type=compress)
        for dex_file in sorted(dex.glob("*.dex")):
            apk.write(dex_file, dex_file.name, compress_type=zipfile.ZIP_DEFLATED)
        for kind in ("misc", "requirements", "source", "build"):
            assets_root = APP_BUILD / f"python/assets/{kind}/release"
            for path in sorted(assets_root.rglob("*")):
                if path.is_file():
                    arc = "assets/" + path.relative_to(assets_root).as_posix()
                    apk.write(path, arc, compress_type=zipfile.ZIP_DEFLATED)
        for so in sorted(JNI_DIR.rglob("*.so")):
            arc = "lib/" + so.relative_to(JNI_DIR).as_posix()
            apk.write(so, arc, compress_type=zipfile.ZIP_STORED)

    aligned = WORK / "app-aligned.apk"
    run([BT / "zipalign", "-f", "-p", "4", unsigned, aligned])

    signed = OUT_DIR / "app-release.apk"
    password = (BUILD / "keystore-password.txt").read_text().strip()
    env = dict(os.environ, KEYSTORE_PASSWORD=password)
    run([
        JAVA, "-jar", BT / "lib/apksigner.jar", "sign",
        "--ks", BUILD / "xmailbox-release.keystore",
        "--ks-key-alias", "xmailbox",
        "--ks-pass", "env:KEYSTORE_PASSWORD",
        "--key-pass", "env:KEYSTORE_PASSWORD",
        "--out", signed, aligned,
    ], env=env)
    run([JAVA, "-jar", BT / "lib/apksigner.jar", "verify", "--verbose", signed])
    print(f"APK: {signed} ({signed.stat().st_size} bytes)")


if __name__ == "__main__":
    sys.exit(main())
