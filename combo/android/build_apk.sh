#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ANDROID_DIR="${ROOT_DIR}/combo/android"
BUILD_DIR="${ANDROID_DIR}/build"
SDK_DIR="${ANDROID_HOME:-/opt/android-sdk}"
BUILD_TOOLS="${SDK_DIR}/build-tools/35.0.0"
PLATFORM_JAR="${SDK_DIR}/platforms/android-34/android.jar"
OUT_APK="${ROOT_DIR}/docs/combo/combo-v.apk"
KEYSTORE_PATH="${KEYSTORE_PATH:-/tmp/tour_avia_v_release.jks}"
KEY_ALIAS="${KEY_ALIAS:-touraviav}"
KEY_PASS="${KEY_PASS:-touraviav2027}"

rm -rf "${BUILD_DIR}"
mkdir -p "${BUILD_DIR}/compiled_res" "${BUILD_DIR}/gen" "${BUILD_DIR}/classes" "${BUILD_DIR}/dex"
mkdir -p "${ANDROID_DIR}/res/mipmap-xxxhdpi" "${ANDROID_DIR}/res/mipmap-xxhdpi"

cp "${ROOT_DIR}/docs/combo/icon-512.png" "${ANDROID_DIR}/res/mipmap-xxxhdpi/ic_launcher.png"
cp "${ROOT_DIR}/docs/combo/icon-192.png" "${ANDROID_DIR}/res/mipmap-xxhdpi/ic_launcher.png"

"${BUILD_TOOLS}/aapt2" compile --dir "${ANDROID_DIR}/res" -o "${BUILD_DIR}/compiled_res/res.zip"
"${BUILD_TOOLS}/aapt2" link \
  -o "${BUILD_DIR}/unsigned.apk" \
  -I "${PLATFORM_JAR}" \
  --manifest "${ANDROID_DIR}/AndroidManifest.xml" \
  --java "${BUILD_DIR}/gen" \
  --min-sdk-version 24 \
  --target-sdk-version 34 \
  "${BUILD_DIR}/compiled_res/res.zip"

javac --release 8 \
  -classpath "${PLATFORM_JAR}" \
  -d "${BUILD_DIR}/classes" \
  "${BUILD_DIR}/gen/ru/yinuo/touraviav/R.java" \
  "${ANDROID_DIR}/src/ru/yinuo/touraviav/MainActivity.java"

"${BUILD_TOOLS}/d8" \
  --min-api 24 \
  --lib "${PLATFORM_JAR}" \
  --output "${BUILD_DIR}/dex" \
  $(find "${BUILD_DIR}/classes" -name '*.class')

(cd "${BUILD_DIR}/dex" && zip -q -u "${BUILD_DIR}/unsigned.apk" classes.dex)
"${BUILD_TOOLS}/zipalign" -f -p 4 "${BUILD_DIR}/unsigned.apk" "${BUILD_DIR}/aligned.apk"

if [ ! -f "${KEYSTORE_PATH}" ]; then
  keytool -genkeypair -v \
    -keystore "${KEYSTORE_PATH}" \
    -alias "${KEY_ALIAS}" \
    -keyalg RSA \
    -keysize 2048 \
    -validity 10000 \
    -storepass "${KEY_PASS}" \
    -keypass "${KEY_PASS}" \
    -dname "CN=TourAvia-V, OU=Mobile, O=TourvisorMonitor, L=Ekaterinburg, C=RU"
fi

"${BUILD_TOOLS}/apksigner" sign \
  --ks "${KEYSTORE_PATH}" \
  --ks-key-alias "${KEY_ALIAS}" \
  --ks-pass "pass:${KEY_PASS}" \
  --key-pass "pass:${KEY_PASS}" \
  --v1-signing-enabled true \
  --v2-signing-enabled true \
  --v3-signing-enabled true \
  --v4-signing-enabled false \
  --out "${OUT_APK}" \
  "${BUILD_DIR}/aligned.apk"

rm -f "${OUT_APK}.idsig"
"${BUILD_TOOLS}/apksigner" verify --verbose "${OUT_APK}"
ls -lh "${OUT_APK}"
rm -rf "${BUILD_DIR}"
