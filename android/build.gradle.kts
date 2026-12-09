plugins {
    id("com.android.application") version "8.13.2" apply false
    id("org.jetbrains.kotlin.android") version "2.2.21" apply false
}

// The project lives in OneDrive, so local builds can be kept outside it.
System.getenv("SLOWDREAMER_BUILD_DIR")?.let { base ->
    allprojects { layout.buildDirectory.set(file("$base/${project.name}")) }
}
