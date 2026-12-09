# Android Release Signing Configuration & Runbook
**K² FRS Operations Documentation**  
*Status: IMPLEMENTED & VERIFIED*

---

## 1. Overview & Security Mandate

All release Android APK builds for the Teacher Mobile application (`apps/teacher_mobile`) are fail-closed on institutional release signing credentials and signed class-pack verification keys.

### Critical Invariants
1. **Fail-Closed Release Builds:** `apps/teacher_mobile/android/app/build.gradle.kts` and `.github/workflows/deploy.yml` abort any `*Release` build if the keystore or passwords are missing — CI does **not** mint fallback self-signed keystores.
2. **Embedded Class-Pack Public Key & Signer Pinning:** `.github/workflows/deploy.yml` injects `CLASS_PACK_PUBLIC_KEY_B64` via `--dart-define` and verifies the APK signing certificate SHA-256 against `EXPECTED_SIGNER_SHA256` using `apksigner`.
3. **Zero Secret Leakage:** Keystore files (`.jks`, `.keystore`) and credentials must never be committed to Git (`.gitignore` excludes keystore patterns).

---

## 2. Gradle Signing Architecture (`build.gradle.kts`)

`apps/teacher_mobile/android/app/build.gradle.kts` reads `KEYSTORE_PATH`, `KEYSTORE_PASSWORD`, `KEY_ALIAS`, and `KEY_PASSWORD` (via environment variables or Gradle properties) and searches common relative keystore filenames (`ci-release-keystore.jks`, `upload-keystore.jks`):

```kotlin
signingConfigs {
    create("release") {
        val keystorePath = System.getenv("KEYSTORE_PATH") ?: project.findProperty("KEYSTORE_PATH") as String?
        // Searches keystorePath plus ci-release-keystore.jks / upload-keystore.jks
        // Fails closed with GradleException if any Release task runs without a valid keystore & credentials
    }
}
```

---

## 3. GitHub Actions CI/CD Secrets Setup

Configure the following secrets in **GitHub Repository Settings -> Secrets and variables -> Actions**:

| Secret Name | Description | Required |
| :--- | :--- | :---: |
| `KEYSTORE_BASE64` | Base64-encoded `.jks` keystore file | Yes |
| `KEYSTORE_PASSWORD` | KeyStore password | Yes |
| `KEY_ALIAS` | Signing key alias (e.g., `k2_frs_release_key`) | Yes |
| `KEY_PASSWORD` | Private key password | Yes |
| `CLASS_PACK_PUBLIC_KEY_B64` | Base64 ECDSA P-256 public key for verifying offline class packs | Yes |
| `EXPECTED_SIGNER_SHA256` | Expected SHA-256 certificate digest validated by `apksigner` | Yes |
| `PROD_API_URL` | Backend API URL (`--dart-define=API_URL=...`, defaults to `https://api.frs.kucet.ac.in/api/v1`) | Optional |

### Generating an Institutional Keystore
```bash
keytool -genkeypair -v \
  -keystore upload-keystore.jks \
  -alias k2_frs_release_key \
  -keyalg RSA \
  -keysize 4096 \
  -validity 10000 \
  -storetype JKS

base64 -w 0 upload-keystore.jks > keystore_base64.txt
# Copy into GitHub Secret KEYSTORE_BASE64, then delete temporary txt file
rm keystore_base64.txt
```

---

## 4. GitHub Actions Workflow (`.github/workflows/deploy.yml`)

The `build-mobile-apk` job in `.github/workflows/deploy.yml`:
1. Validates `KEYSTORE_BASE64`, `KEYSTORE_PASSWORD`, `KEY_ALIAS`, and `KEY_PASSWORD` are non-empty and decodes `$RUNNER_TEMP/upload-keystore.jks` (`chmod 600`).
2. Checks `CLASS_PACK_PUBLIC_KEY_B64` and builds the APK with `--dart-define="API_URL=$PROD_API_URL"` and `--dart-define="CLASS_PACK_PUBLIC_KEY_B64=$CLASS_PACK_PUBLIC_KEY_B64"`.
3. Extracts signing cert digest with `apksigner verify --print-certs` and verifies an exact match with `EXPECTED_SIGNER_SHA256`.
4. Scans the APK (`python scripts/scan_biometric_artifacts.py --archive ...`) before uploading artifact `frs-teacher-app-official-release`.

---

## 5. Local Release Build Runbook

Set environment variables (or Gradle `-P` properties) without committing credentials:

```bash
export KEYSTORE_PATH="/path/to/upload-keystore.jks"
export KEYSTORE_PASSWORD="your_keystore_password"
export KEY_ALIAS="k2_frs_release_key"
export KEY_PASSWORD="your_key_password"

cd apps/teacher_mobile
flutter build apk --release --dart-define="CLASS_PACK_PUBLIC_KEY_B64=<b64_key>"
```
