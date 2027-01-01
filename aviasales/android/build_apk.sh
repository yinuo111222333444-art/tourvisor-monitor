#!/usr/bin/env bash
set -euo pipefail

# Сборка подписанного APK-файла docs/aviasales/aviasales-v.apk без тяжёлых фреймворков
# Работает локально и на GitHub Actions (ubuntu-latest с предустановленным Android SDK).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AVIASALES_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$AVIASALES_DIR/.." && pwd)"
DOCS_DIR="$REPO_ROOT/docs/aviasales"
BUILD_DIR="$SCRIPT_DIR/.build"
OUT_APK="$DOCS_DIR/aviasales-v.apk"
KEYSTORE="$SCRIPT_DIR/release.keystore"
KEY_ALIAS="aviasalesv"
KEY_PASS="AviasalesV2027!"

# Поиск Android SDK
SDK_DIR=""
for cand in "${ANDROID_HOME:-}" "${ANDROID_SDK_ROOT:-}" "/opt/android-sdk" "/usr/local/lib/android/sdk" "$HOME/Android/Sdk"; do
  if [ -n "$cand" ] && [ -d "$cand/build-tools" ] && [ -d "$cand/platforms" ]; then
    SDK_DIR="$cand"
    break
  fi
done
if [ -z "$SDK_DIR" ]; then
  echo "ERROR: Android SDK не найден" >&2
  exit 1
fi

# Выбор build-tools (последняя доступная версия >= 34)
BT_VER="$(ls -1 "$SDK_DIR/build-tools" | sort -V | tail -n 1)"
BT_DIR="$SDK_DIR/build-tools/$BT_VER"

# Выбор platform (предпочтительно android-34, иначе последняя доступная)
PLAT_JAR=""
if [ -f "$SDK_DIR/platforms/android-34/android.jar" ]; then
  PLAT_JAR="$SDK_DIR/platforms/android-34/android.jar"
else
  PLAT_DIR="$(ls -1d "$SDK_DIR/platforms/android-"* | sort -V | tail -n 1)"
  PLAT_JAR="$PLAT_DIR/android.jar"
fi

echo "[APK] SDK=$SDK_DIR | build-tools=$BT_VER | platform=$PLAT_JAR"

# Убеждаемся, что иконки PWA сгенерированы
if [ ! -f "$DOCS_DIR/icon-192.png" ] || [ ! -f "$DOCS_DIR/icon-512.png" ]; then
  python3 "$AVIASALES_DIR/build_site.py"
fi

rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR/res/mipmap-xxhdpi" "$BUILD_DIR/res/mipmap-xxxhdpi" "$BUILD_DIR/res/values" "$BUILD_DIR/gen" "$BUILD_DIR/obj" "$BUILD_DIR/dex"

cp "$SCRIPT_DIR/res/values/styles.xml" "$BUILD_DIR/res/values/styles.xml"
cp "$DOCS_DIR/icon-192.png" "$BUILD_DIR/res/mipmap-xxhdpi/ic_launcher.png"
cp "$DOCS_DIR/icon-512.png" "$BUILD_DIR/res/mipmap-xxxhdpi/ic_launcher.png"

# 1. Компиляция и линковка ресурсов (aapt2)
"$BT_DIR/aapt2" compile --dir "$BUILD_DIR/res" -o "$BUILD_DIR/res.zip"
"$BT_DIR/aapt2" link \
  -o "$BUILD_DIR/unsigned.apk" \
  -I "$PLAT_JAR" \
  --manifest "$SCRIPT_DIR/AndroidManifest.xml" \
  --java "$BUILD_DIR/gen" \
  --min-sdk-version 24 \
  --target-sdk-version 34 \
  --auto-add-overlay \
  "$BUILD_DIR/res.zip"

# 2. Компиляция Java -> .class
javac --release 11 \
  -classpath "$PLAT_JAR" \
  -d "$BUILD_DIR/obj" \
  "$BUILD_DIR/gen/ru/yinuo/aviasalesv/R.java" \
  "$SCRIPT_DIR/src/ru/yinuo/aviasalesv/MainActivity.java"

# 3. Конвертация .class -> classes.dex (d8)
D8_BIN="$BT_DIR/d8"
if [ ! -x "$D8_BIN" ]; then
  D8_BIN="$(command -v d8)"
fi
"$D8_BIN" --min-api 24 --lib "$PLAT_JAR" --output "$BUILD_DIR/dex" \
  $(find "$BUILD_DIR/obj" -name '*.class')

# 4. Добавление classes.dex в APK
(cd "$BUILD_DIR/dex" && zip -q -u "$BUILD_DIR/unsigned.apk" classes.dex)

# 5. Выравнивание (zipalign)
"$BT_DIR/zipalign" -p -f 4 "$BUILD_DIR/unsigned.apk" "$BUILD_DIR/aligned.apk"

# 6. Создание keystore (если отсутствует) и подпись v1 + v2 + v3 (apksigner)
if [ ! -f "$KEYSTORE" ]; then
  keytool -genkeypair -v \
    -keystore "$KEYSTORE" \
    -alias "$KEY_ALIAS" \
    -keyalg RSA \
    -keysize 2048 \
    -validity 10000 \
    -storepass "$KEY_PASS" \
    -keypass "$KEY_PASS" \
    -dname "CN=Aviasales-V, OU=Mobile, O=Yinuo, L=Moscow, C=RU"
fi

mkdir -p "$DOCS_DIR"
"$BT_DIR/apksigner" sign \
  --ks "$KEYSTORE" \
  --ks-key-alias "$KEY_ALIAS" \
  --ks-pass "pass:$KEY_PASS" \
  --key-pass "pass:$KEY_PASS" \
  --v1-signing-enabled true \
  --v2-signing-enabled true \
  --v3-signing-enabled true \
  --out "$OUT_APK" \
  "$BUILD_DIR/aligned.apk"

# 7. Проверка подписи APK
"$BT_DIR/apksigner" verify --verbose "$OUT_APK"
ls -lh "$OUT_APK"

# Удаляем временную папку сборки
rm -rf "$BUILD_DIR"
echo "[APK] Готово: $OUT_APK"
