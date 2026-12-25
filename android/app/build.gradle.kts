plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

val repoRoot = rootProject.projectDir.parentFile
val sharedPythonDir = layout.buildDirectory.dir("generated/chaquopy/python")

val sharedSrcModules = listOf(
    "__init__.py",
    "models.py",
    "dates.py",
    "portal.py",
    "engine.py",
    "ui_parse.py",
    "reservation_reader.py",
    "db.py",
    "report.py",
    "config.py",
    "scheduler.py",
    "notify.py",
)

// Mirror ONLY the pure/reusable Python modules from ../../src and ../../tests/fakes.py
// into the gitignored build directory so there are no divergent source copies checked in,
// and Mac-only files (appium_device.py, credentials.py, main.py, data/, .env, screenshots/)
// are never packaged into the APK.
val syncSharedPython by tasks.registering(Sync::class) {
    into(sharedPythonDir)
    from(repoRoot.resolve("src")) {
        include(sharedSrcModules)
        into("src")
    }
    from(repoRoot.resolve("tests")) {
        include("__init__.py", "fakes.py")
        into("tests")
    }
}

android {
    namespace = "com.progressmealbot.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.progressmealbot.app"
        minSdk = 30
        targetSdk = 34
        versionCode = 1
        versionName = "0.1.0-phase1"

        ndk {
            // OPPO CPH2121 (Android 12 / API 31) is arm64-v8a; Python 3.13 is 64-bit only.
            abiFilters += listOf("arm64-v8a")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }
}

chaquopy {
    defaultConfig {
        version = "3.13"
        buildPython("/opt/homebrew/bin/python3.13")

        pip {
            install("PyYAML==6.0.3")
            install("tzdata")
        }
    }

    sourceSets {
        getByName("main") {
            srcDir("src/main/python")
            srcDir(sharedPythonDir)
        }
    }
}

tasks.configureEach {
    if (name.contains("Python", ignoreCase = true) && name != syncSharedPython.name) {
        dependsOn(syncSharedPython)
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.appcompat:appcompat:1.7.0")
}
