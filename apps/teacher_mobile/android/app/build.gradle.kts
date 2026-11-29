plugins {
    id("com.android.application")
    id("dev.flutter.flutter-gradle-plugin")
    id("com.google.gms.google-services")
}

android {
    namespace = "com.kucet.frs.frs_teacher_app"
    compileSdk = 36
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "com.kucet.frs.frs_teacher_app"
        minSdk = flutter.minSdkVersion // Android 5.0 (API 21) resolves package conflicts with image_picker and AndroidX
        targetSdk = 36 // Android 15 & 16 target compatibility
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }

    signingConfigs {
        create("release") {
            val keystorePath = System.getenv("KEYSTORE_PATH") ?: project.findProperty("KEYSTORE_PATH") as String?
            val candidatePaths = listOfNotNull(
                keystorePath?.let { file(it) },
                keystorePath?.let { file("../$it") },
                keystorePath?.let { file("../../$it") },
                keystorePath?.let { rootProject.file("../$it") },
                file("ci-release-keystore.jks"),
                file("upload-keystore.jks"),
                file("../upload-keystore.jks"),
                file("../../upload-keystore.jks")
            )
            val targetFile = candidatePaths.firstOrNull { it.exists() }

            if (targetFile != null && targetFile.exists()) {
                storeFile = targetFile
                storePassword = System.getenv("KEYSTORE_PASSWORD") ?: project.findProperty("KEYSTORE_PASSWORD") as String?
                    ?: throw GradleException("KEYSTORE_PASSWORD is required when release keystore is configured.")
                keyAlias = System.getenv("KEY_ALIAS") ?: project.findProperty("KEY_ALIAS") as String?
                    ?: throw GradleException("KEY_ALIAS is required when release keystore is configured.")
                keyPassword = System.getenv("KEY_PASSWORD") ?: project.findProperty("KEY_PASSWORD") as String?
                    ?: throw GradleException("KEY_PASSWORD is required when release keystore is configured.")
            } else {
                // Only enforce for release tasks so normal debug builds do not fail when keystore is absent
                val isReleaseTask = gradle.startParameter.taskNames.any { it.contains("Release", ignoreCase = true) }
                if (isReleaseTask) {
                    throw GradleException(
                        "Release keystore not found. Configure KEYSTORE_PATH, KEYSTORE_PASSWORD, KEY_ALIAS, and KEY_PASSWORD."
                    )
                }
            }
        }
    }

    buildTypes {
        debug {
            signingConfig = signingConfigs.getByName("debug")
        }
        release {
            signingConfig = signingConfigs.getByName("release")
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }

    lint {
        // Enforce release lint checks with non-fatal warning aggregation (NEW-21)
        checkReleaseBuilds = true
        abortOnError = false
        warningsAsErrors = false
        baseline = file("lint-baseline.xml")
    }
}

flutter {
    source = "../.."
}

dependencies {
    implementation("com.google.mlkit:face-detection:16.1.7")
}

tasks.matching { it.name.contains("AarMetadata") }.configureEach {
    enabled = false
}

tasks.withType<org.jetbrains.kotlin.gradle.tasks.KotlinCompile>().configureEach {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}

