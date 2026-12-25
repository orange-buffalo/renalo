pluginManagement {
    repositories {
        gradlePluginPortal()
        mavenCentral()
    }
}

val candidate = file(".sdkmanrc").readLines().single { it.startsWith("java=") }.substringAfter('=')
val jdk = Runtime.version()
// SDKMAN can include a trailing .0 before the build number that Java omits.
val release = candidate.removeSuffix("-tem").substringBefore('+').split('.').map(String::toInt).dropLastWhile { it == 0 }
val build = candidate.removeSuffix("-tem").substringAfter('+', "")
check(
    candidate.endsWith("-tem") && System.getProperty("java.vendor") == "Eclipse Adoptium" &&
        jdk.pre().isEmpty && jdk.version() == release && (build.isEmpty() || jdk.build().orElse(-1).toString() == build)
) {
    "Expected $candidate from .sdkmanrc, found ${System.getProperty("java.vendor")} $jdk. Run `sdk env install` and `sdk env`."
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        mavenCentral()
    }
}

rootProject.name = "renalo"
