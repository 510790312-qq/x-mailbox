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

    # Dependency jars from the Gradle-resolved runtime classpath
    # (Compose + Kyant backdrop for the bodle-voice liquid-glass nav).
    dep_jars = []
    dep_native = []  # (arcname, bytes) .so from AARs
    deps_dir = WORK / "deps"
    deps_dir.mkdir(parents=True)
    classpath_file = PROJECT / "app/build/runtime-classpath.txt"
    if classpath_file.is_file():
        for line in classpath_file.read_text().splitlines():
            path = Path(line.strip())
            if not path.is_file():
                continue
            if path.suffix == ".aar":
                with zipfile.ZipFile(path) as z:
                    names = z.namelist()
                    if "classes.jar" in names:
                        out = deps_dir / f"{path.parent.parent.name}-{path.stem}.jar"
                        out.write_bytes(z.read("classes.jar"))
                        dep_jars.append(out)
                    for name in names:
                        # arm64 only (see abiFilters in build.gradle):
                        # skip x86/x86_64/armeabi native libs from AARs.
                        if (name.startswith("jni/arm64-v8a/")
                                and name.endswith(".so")):
                            dep_native.append(
                                ("lib/" + name[len("jni/"):], z.read(name)))
            elif path.suffix == ".jar":
                dep_jars.append(path)
    seen_jars = set()
    unique_jars = []
    for jar in dep_jars:
        if jar.name in seen_jars or "chaquopy_java" in jar.name:
            continue
        seen_jars.add(jar.name)
        unique_jars.append(jar)
    dep_jars = unique_jars
    dep_cp = ":".join(str(j) for j in dep_jars)

    # Compile Kotlin (bodle-voice glass nav + host) with the Compose plugin.
    kotlin_sources = sorted(
        (PROJECT / "app/src/main/kotlin").rglob("*.kt"))
    if kotlin_sources:
        kotlinc = (BUILD / "local-maven/org/jetbrains/kotlin"
                   / "kotlin-compiler-embeddable/2.4.21"
                   / "kotlin-compiler-embeddable-2.4.21.jar")
        compose_plugin = (BUILD / "local-maven/org/jetbrains/kotlin"
                          / "kotlin-compose-compiler-plugin-embeddable/2.4.21"
                          / "kotlin-compose-compiler-plugin-embeddable-2.4.21.jar")
        stdlib = ":".join(str(BUILD / "local-maven" / rel) for rel in (
            "org/jetbrains/kotlin/kotlin-stdlib/2.4.21/kotlin-stdlib-2.4.21.jar",
            "org/jetbrains/kotlinx/kotlinx-coroutines-core-jvm/1.10.2/kotlinx-coroutines-core-jvm-1.10.2.jar",
            "org/jetbrains/annotations/23.0.0/annotations-23.0.0.jar",
        ))
        run([
            JAVA, "-Xmx2g", "-cp", f"{kotlinc}:{stdlib}",
            "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",
            "-classpath", f"{ANDROID_JAR}:{R_JAR}:{dep_cp}",
            "-Xplugin=" + str(compose_plugin),
            "-jvm-target", "17",
            "-no-stdlib", "-no-reflect",
            "-d", classes, *kotlin_sources,
        ])

    # Compile Java (MainActivity + R classes from R.jar).
    sources = list((PROJECT / "app/src/main/java").rglob("*.java"))
    run([
        JAVAC, "-source", "17", "-target", "17", "-encoding", "UTF-8",
        "-cp", f"{ANDROID_JAR}:{CHAQUOPY_JAVA}:{R_JAR}:{classes}:{dep_cp}",
        "-d", classes, *sources,
    ])
    with zipfile.ZipFile(R_JAR) as z:
        z.extractall(classes)

    # Dex (includes Chaquopy Java runtime + Compose/backdrop classes).
    run([
        JAVA, "-Xmx2g", "-cp", BT / "lib/d8.jar", "com.android.tools.r8.D8",
        "--release", "--min-api", "24", "--lib", ANDROID_JAR,
        "--output", dex, *sorted(classes.rglob("*.class")),
        CHAQUOPY_JAVA, *dep_jars,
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
            if so.parent.name != "arm64-v8a":
                continue
            arc = "lib/" + so.relative_to(JNI_DIR).as_posix()
            apk.write(so, arc, compress_type=zipfile.ZIP_STORED)
        seen_native = set()
        for arc, data in dep_native:
            if arc in seen_native:
                continue
            seen_native.add(arc)
            apk.writestr(arc, data, compress_type=zipfile.ZIP_STORED)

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
