// Copyright 2026 CloakBrowser Open Contributors
// SPDX-License-Identifier: MIT

#ifndef COMPONENTS_CLOAKBROWSER_SWITCHES_H_
#define COMPONENTS_CLOAKBROWSER_SWITCHES_H_

#include <map>
#include <string>
#include <string_view>
#include <vector>

#if defined(COMPONENT_BUILD)
#if defined(_WIN32)
#if defined(CLOAKBROWSER_IMPLEMENTATION)
#define CLOAKBROWSER_EXPORT __declspec(dllexport)
#else
#define CLOAKBROWSER_EXPORT __declspec(dllimport)
#endif
#else
#if defined(CLOAKBROWSER_IMPLEMENTATION)
#define CLOAKBROWSER_EXPORT __attribute__((visibility("default")))
#else
#define CLOAKBROWSER_EXPORT
#endif
#endif
#else
#define CLOAKBROWSER_EXPORT
#endif

namespace cloakbrowser {
namespace switches {

// Core identity switches.
CLOAKBROWSER_EXPORT extern const char kFingerprint[];
CLOAKBROWSER_EXPORT extern const char kFingerprintPlatform[];
CLOAKBROWSER_EXPORT extern const char kFingerprintPlatformVersion[];
CLOAKBROWSER_EXPORT extern const char kFingerprintBrand[];
CLOAKBROWSER_EXPORT extern const char kFingerprintBrandVersion[];
CLOAKBROWSER_EXPORT extern const char kFingerprintLocale[];

// Display, window, and headless geometry switches.
CLOAKBROWSER_EXPORT extern const char kFingerprintScreenWidth[];
CLOAKBROWSER_EXPORT extern const char kFingerprintScreenHeight[];
CLOAKBROWSER_EXPORT extern const char kFingerprintTaskbarHeight[];
CLOAKBROWSER_EXPORT extern const char kFingerprintDisplayDpr[];
CLOAKBROWSER_EXPORT extern const char kFingerprintWindowChrome[];
CLOAKBROWSER_EXPORT extern const char kFingerprintHeadless[];

// Hardware and storage quota switches.
CLOAKBROWSER_EXPORT extern const char kFingerprintHardwareConcurrency[];
CLOAKBROWSER_EXPORT extern const char kFingerprintDeviceMemory[];
CLOAKBROWSER_EXPORT extern const char kFingerprintMaxTouchPoints[];
CLOAKBROWSER_EXPORT extern const char kFingerprintStorageQuota[];

// GPU and rendering noise switches.
CLOAKBROWSER_EXPORT extern const char kFingerprintGpuVendor[];
CLOAKBROWSER_EXPORT extern const char kFingerprintGpuRenderer[];
CLOAKBROWSER_EXPORT extern const char kFingerprintNoise[];

// Speech, font metrics, and sensor persona switches.
CLOAKBROWSER_EXPORT extern const char kFingerprintSapiVoices[];
CLOAKBROWSER_EXPORT extern const char kFingerprintWindowsFontMetrics[];
CLOAKBROWSER_EXPORT extern const char kFingerprintBattery[];
CLOAKBROWSER_EXPORT extern const char kFingerprintNetwork[];
CLOAKBROWSER_EXPORT extern const char kFingerprintBluetooth[];

// Timezone, search, and cookie switches.
CLOAKBROWSER_EXPORT extern const char kFingerprintTimezone[];
CLOAKBROWSER_EXPORT extern const char kFingerprintSearchEngine[];
CLOAKBROWSER_EXPORT extern const char kFingerprintAllow3pCookies[];
CLOAKBROWSER_EXPORT extern const char kFingerprintPortableCookies[];

// WebRTC and transparent proxy switches.
CLOAKBROWSER_EXPORT extern const char kFingerprintWebrtcIp[];
CLOAKBROWSER_EXPORT extern const char kFingerprintTransparentProxy[];
CLOAKBROWSER_EXPORT extern const char kFingerprintTransparentProxyDns[];

// Open persona JSON dataset file path (clean-room replacement for encrypted
// binary tables; no license or network gate).
CLOAKBROWSER_EXPORT extern const char kFingerprintTables[];

// Returns all 32 supported switch names (without leading "--").
CLOAKBROWSER_EXPORT const std::vector<const char*>& AllSwitchNames();

// Returns true if |name| (without leading "--") is a recognized switch.
CLOAKBROWSER_EXPORT bool IsKnownSwitch(std::string_view name);

// Parses raw argv-style flags (e.g. "--fingerprint=42424",
// "--fingerprint-portable-cookies") into a normalized map keyed by switch name
// without leading dashes. Unrecognized non-fingerprint flags are ignored unless
// |include_unknown| is true.
CLOAKBROWSER_EXPORT std::map<std::string, std::string> ParseCommandLineArgs(
    const std::vector<std::string>& args,
    bool include_unknown = false);

CLOAKBROWSER_EXPORT std::map<std::string, std::string> ParseCommandLineArgs(
    int argc,
    const char* const* argv,
    bool include_unknown = false);

}  // namespace switches
}  // namespace cloakbrowser

#endif  // COMPONENTS_CLOAKBROWSER_SWITCHES_H_
