import java.time.LocalDate
import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.pmwp.slowdreamer"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.pmwp.slowdreamer"
        minSdk = 26
        targetSdk = 35
        // Each GitHub build counts up, so a new APK installs over the old one.
        versionCode = System.getenv("GITHUB_RUN_NUMBER")?.toIntOrNull() ?: 1
        versionName = "0.8.2"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("String", "BUILD_DATE", "\"${LocalDate.now()}\"")
        // 64-bit ARM (nearly every phone since 2017) and the emulator: the beat finder's runtime is 20 MB for each kind.
        ndk { abiFilters += listOf("arm64-v8a", "x86_64") }
    }
    signingConfigs {
        // A fixed test key: without it each build gets a new key and Android refuses to update, forcing an
        // uninstall that loses projects. It is kept out of the (open source) code: SLOWDREAMER_KEYSTORE names the
        // file (on the owner's computer in SDBuild/android-key under %LOCALAPPDATA%; on GitHub a secret). Without it,
        // Android's own debug key is used.
        val testKey = System.getenv("SLOWDREAMER_KEYSTORE")?.let { file(it) }
        if (testKey != null && testKey.exists()) {
            getByName("debug") {
                storeFile = testKey
                storePassword = "android"
                keyAlias = "androiddebugkey"
                keyPassword = "android"
            }
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures {
        buildConfig = true
    }
    androidResources {
        noCompress += listOf("onnx", "f32")  // the beat model is copied out by size (openFd needs it stored as is)
    }
    testOptions {
        unitTests.isReturnDefaultValues = true
    }
}

kotlin {
    compilerOptions { jvmTarget.set(JvmTarget.JVM_17) }
}

dependencies {
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.media3:media3-exoplayer:1.4.1")
    implementation("androidx.media3:media3-ui:1.4.1")
    implementation("com.google.ai.edge.litert:litert:1.0.1")
    // The trained beat finder (Beat This!, as on Windows) runs with ONNX Runtime (owner, 17 Nov).
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.20.0")
    implementation("androidx.media3:media3-transformer:1.4.1")
    implementation("androidx.media3:media3-effect:1.4.1")
    implementation("com.google.android.gms:play-services-auth-blockstore:16.4.0")
    implementation("androidx.webkit:webkit:1.12.1")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
}
